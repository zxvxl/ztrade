# Z-Trade 测试框架与验证清单

**版本**: 1.0
**适用模块**: M01-M09 全部模块
**测试工具**: pytest >= 8.0, pytest-asyncio, pytest-cov
**配置**: `pyproject.toml` [tool.pytest.ini_options]

---

## 1. 测试架构总览

```
tests/
├── conftest.py                    # 全局 fixtures (Redis mock, DB factory, MessageBus)
├── unit/                          # 单元测试 (无外部依赖)
│   ├── conftest.py                # unit fixtures
│   ├── test_cache.py              # 已有
│   ├── test_risk_rules.py         # 已有
│   ├── test_runtime_config.py     # 已有
│   ├── test_protection_engine.py  # 已有
│   ├── test_trading_node.py       # 已有
│   ├── test_decision_store.py     # 新增 (M07)
│   ├── test_node_id.py            # 新增 (M01)
│   ├── test_enums.py              # 新增 (M01)
│   ├── test_cache_key.py          # 新增 (M01)
│   ├── test_data_engine.py        # 新增 (M02)
│   ├── test_signal_engine.py      # 新增 (M03)
│   ├── test_risk_engine.py        # 新增 (M04)
│   ├── test_execution_engine.py   # 新增 (M05)
│   ├── test_alert_store.py        # 新增 (M07)
│   ├── test_command_handler.py    # 新增 (M08)
│   └── test_webapi_decisions.py   # 新增 (M09)
├── integration/                   # 集成测试 (多组件协作)
│   ├── conftest.py                # integration fixtures
│   ├── test_signal_flow.py        # 已有
│   ├── test_backtest_e2e.py       # 已有
│   ├── test_decision_pipeline.py  # 新增: Signal→Risk→Order→DecisionStore
│   ├── test_concurrent_rw.py      # 新增: DecisionStore 并发读写
│   ├── test_command_flow.py       # 新增: WebAPI→Command→TradingNode
│   └── test_websocket_snapshot.py # 新增: WebSocket 2s 快照
└── benchmark/                     # 性能基准测试 (可选, CI 不强制)
    ├── bench_decision_store.py    # DecisionStore 读写吞吐
    └── bench_risk_engine.py       # RiskEngine 规则链延迟
```

### 1.1 测试分层原则

| 层级 | 目的 | 允许依赖 | 运行时间 | CI 策略 |
|------|------|---------|---------|---------|
| **unit** | 验证单个类/函数的逻辑正确性 | 无外部依赖, Mock Redis/DB | < 1s/test | 每次提交 |
| **integration** | 验证多组件协作 | 内存 SQLite, Mock Redis | < 5s/test | 每次 PR |
| **benchmark** | 验证性能指标 | 临时文件 SQLite | < 30s/test | 手动触发 |

### 1.2 Mock 策略

```
外部依赖        →  Mock 方式                   →  适用层级
─────────────────────────────────────────────────────────────
Redis           →  unittest.mock.MagicMock       →  unit
SQLite DB       →  ":memory:" 临时数据库          →  unit + integration
交易所 API       →  PaperExecutor (已有)          →  integration
WebSocket       →  fastapi.testclient.TestClient →  unit + integration
文件系统 (JSONL) →  tmp_path fixture             →  unit
MessageBus      →  LiveMessageBus (已有, 内存)    →  integration
Clock           →  SimulatedClock (已有)          →  integration
```

---

## 2. 全局 Fixtures

### 2.1 conftest.py (根目录)

```python
"""tests/conftest.py

全局测试 fixtures。
"""

from __future__ import annotations

import sqlite3
import tempfile
import os
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from ztrade.infra.cache import Cache
from ztrade.infra.clock import SimulatedClock
from ztrade.infra.message_bus import LiveMessageBus


# ── Redis Mock ───────────────────────────────────────────────────────────

@pytest.fixture
def mock_redis():
    """创建 Redis mock, 支持基本的 HASH/LIST/PUBSUB 操作。"""
    redis = MagicMock()
    _store = {}

    def hset(key, field, value):
        _store.setdefault(key, {})[field] = value

    def hget(key, field):
        return _store.get(key, {}).get(field)

    def hgetall(key):
        return _store.get(key, {})

    def hmset(key, mapping):
        _store.setdefault(key, {}).update(mapping)

    def exists(key):
        return key in _store

    def delete(key):
        _store.pop(key, None)

    redis.hset = hset
    redis.hget = hget
    redis.hgetall = hgetall
    redis.hmset = hmset
    redis.exists = exists
    redis.delete = delete
    redis._store = _store  # 用于测试验证

    return redis


# ── SQLite 临时数据库 ────────────────────────────────────────────────────

@pytest.fixture
def tmp_db_path(tmp_path):
    """返回临时目录下的 SQLite 数据库路径。"""
    return str(tmp_path / "test_decisions.db")


@pytest.fixture
def memory_db():
    """创建内存 SQLite 连接 (最快, 适合 unit test)。"""
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA journal_mode=WAL")
    yield conn
    conn.close()


# ── 通用组件 ─────────────────────────────────────────────────────────────

@pytest.fixture
def clock():
    """模拟时钟。"""
    return SimulatedClock()


@pytest.fixture
def bus():
    """内存消息总线。"""
    return LiveMessageBus()


@pytest.fixture
def cache():
    """无 Redis 的 Cache 实例 (仅 L1 内存)。"""
    return Cache(exchange="test", redis_client=None)


# ── 交易数据 Factories ──────────────────────────────────────────────────

@pytest.fixture
def candle_factory():
    """K线事件工厂函数。"""
    from ztrade.core.events.market import CandleEvent

    def _make(
        symbol: str = "BTCUSDT",
        interval: str = "1m",
        price: float = 42000.0,
        ts_open: int = 1_700_000_000_000,
        is_closed: bool = True,
    ) -> CandleEvent:
        p = Decimal(str(price))
        return CandleEvent(
            instrument_id=symbol,
            interval=interval,
            open=p,
            high=p * Decimal("1.001"),
            low=p * Decimal("0.999"),
            close=p,
            volume=Decimal("10.0"),
            ts_open=ts_open,
            ts_close=ts_open + 59_999,
            is_closed=is_closed,
        )

    return _make


@pytest.fixture
def signal_trace_factory():
    """SignalTrace 工厂函数。"""
    from ztrade.core.decision_trace import SignalTrace, MarketSnapshot

    def _make(
        trace_id: str = "sig-test001",
        symbol: str = "BTCUSDT",
        strategy: str = "test_strategy",
        direction: str = "LONG",
    ) -> SignalTrace:
        return SignalTrace(
            trace_id=trace_id,
            timestamp_ms=1_700_000_000_000,
            source="INTERNAL",
            strategy_name=strategy,
            symbol=symbol,
            direction=direction,
            market_snapshot=MarketSnapshot(
                timestamp_ms=1_700_000_000_000,
                symbol=symbol,
                current_price=Decimal("42000"),
                bid_price=Decimal("41999"),
                ask_price=Decimal("42001"),
            ),
        )

    return _make
```

---

## 3. 各模块单元测试模板

### 3.1 M01 基础设施层测试

```python
"""tests/unit/test_node_id.py"""

import pytest
from ztrade.core.node_id import make_node_id, parse_node_id
from ztrade.core.enums import TradingMode


class TestMakeNodeId:
    def test_basic(self):
        assert make_node_id("binance", "live") == "binance_live"

    def test_paper_mode(self):
        assert make_node_id("binance", "paper") == "binance_paper"

    def test_case_insensitive(self):
        assert make_node_id("BINANCE", "LIVE") == "binance_live"

    def test_strips_whitespace(self):
        assert make_node_id(" binance ", " live ") == "binance_live"

    def test_invalid_exchange_raises(self):
        with pytest.raises(ValueError):
            make_node_id("", "live")

    def test_invalid_mode_raises(self):
        with pytest.raises(ValueError):
            make_node_id("binance", "invalid")

    def test_exchange_too_long_raises(self):
        with pytest.raises(ValueError):
            make_node_id("a" * 21, "live")


class TestParseNodeId:
    def test_basic(self):
        exchange, mode = parse_node_id("binance_live")
        assert exchange == "binance"
        assert mode == TradingMode.LIVE

    def test_paper(self):
        exchange, mode = parse_node_id("okx_paper")
        assert exchange == "okx"
        assert mode == TradingMode.PAPER

    def test_invalid_format_raises(self):
        with pytest.raises(ValueError):
            parse_node_id("nomode")

    def test_invalid_mode_raises(self):
        with pytest.raises(ValueError):
            parse_node_id("binance_invalid")
```

```python
"""tests/unit/test_cache_key.py"""

from ztrade.infra.cache import CacheKey


class TestCacheKey:
    def test_state(self):
        assert CacheKey.state("binance_live") == "state:binance_live"

    def test_account(self):
        assert CacheKey.account("binance_live") == "state:binance_live:account"

    def test_position(self):
        key = CacheKey.position("binance_live", "macro_btc", "BTCUSDT")
        assert key == "state:binance_live:position:macro_btc:BTCUSDT"

    def test_position_pattern(self):
        assert CacheKey.position_pattern("binance_live") == "state:binance_live:position:*"

    def test_order(self):
        key = CacheKey.order("binance_live", "C001")
        assert key == "state:binance_live:order:C001"

    def test_candle(self):
        key = CacheKey.candle("binance_live", "BTCUSDT", "1m")
        assert key == "state:binance_live:candle:BTCUSDT:1m"

    def test_bracket(self):
        key = CacheKey.bracket("binance_live", "pos_123")
        assert key == "state:binance_live:bracket:pos_123"

    def test_cmd(self):
        assert CacheKey.cmd("binance_live") == "cmd:binance_live"

    def test_config_risk(self):
        assert CacheKey.config_risk("binance_live") == "config:binance_live:risk"

    def test_pub_alert(self):
        assert CacheKey.pub_alert("binance_live") == "pub:binance_live:alert"
```

### 3.2 M07 DecisionStore 测试

```python
"""tests/unit/test_decision_store.py"""

import sqlite3
import time
from decimal import Decimal

import pytest

from ztrade.core.decision_trace import (
    IntentStatus,
    MarketSnapshot,
    OrderIntent,
    RiskCheckTrace,
    SignalTrace,
)
from ztrade.infra.decision_store import DecisionStore


@pytest.fixture
def store(tmp_db_path):
    """创建临时 DecisionStore 实例。"""
    s = DecisionStore(db_path=tmp_db_path, node_id="binance_live")
    yield s
    s.close()


@pytest.fixture
def sample_signal():
    return SignalTrace(
        trace_id="sig-test001",
        timestamp_ms=1_700_000_000_000,
        source="INTERNAL",
        strategy_name="test_strategy",
        symbol="BTCUSDT",
        direction="LONG",
        market_snapshot=MarketSnapshot(
            timestamp_ms=1_700_000_000_000,
            symbol="BTCUSDT",
            current_price=Decimal("42000"),
            bid_price=Decimal("41999"),
            ask_price=Decimal("42001"),
        ),
    )


# ── WAL 模式验证 ─────────────────────────────────────────────────────

class TestWALConfig:
    def test_wal_mode_enabled(self, store):
        cursor = store._conn.execute("PRAGMA journal_mode")
        assert cursor.fetchone()[0] == "wal"

    def test_synchronous_normal(self, store):
        cursor = store._conn.execute("PRAGMA synchronous")
        # NORMAL = 1
        assert cursor.fetchone()[0] == 1


# ── node_id 迁移 ─────────────────────────────────────────────────────

class TestNodeIdMigration:
    def test_node_id_column_exists(self, store):
        """迁移后, 三表都有 node_id 列。"""
        for table in ["signal_traces", "risk_check_traces", "order_intents"]:
            cursor = store._conn.execute(f"PRAGMA table_info({table})")
            columns = {row[1] for row in cursor.fetchall()}
            assert "node_id" in columns, f"{table} missing node_id"

    def test_migration_idempotent(self, tmp_db_path):
        """多次实例化不报错 (幂等)。"""
        s1 = DecisionStore(db_path=tmp_db_path, node_id="test1")
        s1.close()
        s2 = DecisionStore(db_path=tmp_db_path, node_id="test2")
        s2.close()  # should not raise


# ── SignalTrace CRUD ──────────────────────────────────────────────────

class TestSignalTraceCRUD:
    def test_save_and_get(self, store, sample_signal):
        assert store.save_signal_trace(sample_signal) is True
        loaded = store.get_signal_trace("sig-test001")
        assert loaded is not None
        assert loaded.trace_id == "sig-test001"
        assert loaded.symbol == "BTCUSDT"
        assert loaded.direction == "LONG"

    def test_save_with_node_id(self, store, sample_signal):
        store.save_signal_trace(sample_signal, node_id="binance_live")
        cursor = store._conn.execute(
            "SELECT node_id FROM signal_traces WHERE trace_id = ?",
            ("sig-test001",),
        )
        assert cursor.fetchone()[0] == "binance_live"

    def test_list_with_filters(self, store, sample_signal):
        store.save_signal_trace(sample_signal)
        results = store.list_signal_traces(symbol="BTCUSDT", limit=10)
        assert len(results) >= 1

    def test_list_empty(self, store):
        results = store.list_signal_traces(symbol="NONEXIST")
        assert results == []

    def test_save_duplicate_replaces(self, store, sample_signal):
        store.save_signal_trace(sample_signal)
        store.save_signal_trace(sample_signal)  # INSERT OR REPLACE
        results = store.list_signal_traces()
        assert len(results) == 1


# ── RiskCheckTrace CRUD ──────────────────────────────────────────────

class TestRiskCheckTraceCRUD:
    def test_save_and_get(self, store, sample_signal):
        store.save_signal_trace(sample_signal)
        risk = RiskCheckTrace(
            trace_id="sig-test001",
            final_decision="APPROVED",
            final_quantity=Decimal("1.0"),
            original_quantity=Decimal("1.5"),
            rule_checks=[],
            check_start_ms=1_700_000_000_000,
            check_end_ms=1_700_000_000_050,
        )
        assert store.save_risk_check_trace(risk) is True
        loaded = store.get_risk_check_trace("sig-test001")
        assert loaded is not None
        assert loaded.final_decision == "APPROVED"

    def test_get_nonexistent(self, store):
        assert store.get_risk_check_trace("nonexistent") is None


# ── OrderIntent CRUD ─────────────────────────────────────────────────

class TestOrderIntentCRUD:
    def test_save_and_get(self, store, sample_signal):
        store.save_signal_trace(sample_signal)
        intent = OrderIntent(
            intent_id="int-test001",
            signal_id="sig-test001",
            exchange="binance",
            symbol="BTCUSDT",
            direction="LONG",
            action="OPEN",
            requested_qty=Decimal("1.0"),
            approved_qty=Decimal("1.0"),
            status=IntentStatus.APPROVED,
            created_at_ms=1_700_000_000_000,
            updated_at_ms=1_700_000_000_000,
        )
        assert store.save_order_intent(intent) is True
        loaded = store.get_order_intent("int-test001")
        assert loaded is not None
        assert loaded.status == IntentStatus.APPROVED

    def test_list_by_status(self, store, sample_signal):
        store.save_signal_trace(sample_signal)
        intent = OrderIntent(
            intent_id="int-test001",
            signal_id="sig-test001",
            exchange="binance",
            symbol="BTCUSDT",
            direction="LONG",
            action="OPEN",
            requested_qty=Decimal("1.0"),
            approved_qty=Decimal("1.0"),
            status=IntentStatus.FILLED,
            created_at_ms=1_700_000_000_000,
            updated_at_ms=1_700_000_000_000,
        )
        store.save_order_intent(intent)
        active = store.list_order_intents(is_active=True)
        inactive = store.list_order_intents(is_active=False)
        assert len(active) == 0
        assert len(inactive) == 1


# ── FullTrace 查询 ───────────────────────────────────────────────────

class TestFullTrace:
    def test_full_trace_returns_all_components(self, store, sample_signal):
        store.save_signal_trace(sample_signal)
        risk = RiskCheckTrace(
            trace_id="sig-test001",
            final_decision="APPROVED",
            final_quantity=Decimal("1.0"),
            original_quantity=Decimal("1.0"),
            rule_checks=[],
            check_start_ms=1_700_000_000_000,
            check_end_ms=1_700_000_000_050,
        )
        store.save_risk_check_trace(risk)
        intent = OrderIntent(
            intent_id="int-test001",
            signal_id="sig-test001",
            exchange="binance",
            symbol="BTCUSDT",
            direction="LONG",
            action="OPEN",
            requested_qty=Decimal("1.0"),
            approved_qty=Decimal("1.0"),
            status=IntentStatus.FILLED,
            created_at_ms=1_700_000_000_000,
            updated_at_ms=1_700_000_000_000,
        )
        store.save_order_intent(intent)

        full = store.get_full_trace("sig-test001")
        assert full is not None
        assert full.signal_trace is not None
        assert full.risk_check_trace is not None
        assert full.order_intent is not None
        assert full.final_status == "FILLED"

    def test_full_trace_signal_only(self, store, sample_signal):
        store.save_signal_trace(sample_signal)
        full = store.get_full_trace("sig-test001")
        assert full is not None
        assert full.signal_trace is not None
        assert full.risk_check_trace is None
        assert full.order_intent is None

    def test_full_trace_nonexistent(self, store):
        assert store.get_full_trace("nonexistent") is None


# ── AlertHistory CRUD ────────────────────────────────────────────────

class TestAlertHistory:
    def test_save_alert(self, store):
        assert store.save_alert(
            alert_id="alert-001",
            timestamp_ms=1_700_000_000_000,
            node_id="binance_live",
            alert_type="risk_trigger",
            severity="critical",
            message="R1 daily loss triggered",
        ) is True

    def test_list_alerts_by_node(self, store):
        store.save_alert("alert-001", 1_700_000_000_000, "binance_live",
                         "risk_trigger", "critical", "R1 triggered")
        store.save_alert("alert-002", 1_700_000_000_000, "okx_live",
                         "data_stale", "warning", "K-line stale")
        results = store.list_alerts(node_id="binance_live")
        assert len(results) == 1
        assert results[0]["alert_id"] == "alert-001"

    def test_update_alert_status(self, store):
        store.save_alert("alert-001", 1_700_000_000_000, "binance_live",
                         "risk_trigger", "critical", "R1 triggered")
        store.update_alert_status("alert-001", "acknowledged")
        results = store.list_alerts(status="acknowledged")
        assert len(results) == 1

    def test_list_alerts_by_type_and_severity(self, store):
        store.save_alert("alert-001", 1_700_000_000_000, "binance_live",
                         "risk_trigger", "critical", "R1")
        store.save_alert("alert-002", 1_700_000_000_001, "binance_live",
                         "data_stale", "warning", "stale")
        results = store.list_alerts(alert_type="risk_trigger", severity="critical")
        assert len(results) == 1


# ── 数据导出 ─────────────────────────────────────────────────────────

class TestExport:
    def test_csv_export(self, store, sample_signal, tmp_path):
        store.save_signal_trace(sample_signal, node_id="binance_live")
        out = str(tmp_path / "export.csv")
        count = store.export_traces_csv("binance_live", 0, 2_000_000_000_000, out)
        assert count == 1
        with open(out) as f:
            lines = f.readlines()
            assert len(lines) == 2  # header + 1 row

    def test_json_export(self, store, sample_signal, tmp_path):
        store.save_signal_trace(sample_signal, node_id="binance_live")
        out = str(tmp_path / "export.jsonl")
        count = store.export_traces_json("binance_live", 0, 2_000_000_000_000, out)
        assert count == 1
```

### 3.3 M02-M06 测试场景清单

每个模块的测试应覆盖以下场景类别:

```python
"""各模块必须包含的测试场景模板

适用于 M02 DataEngine, M03 SignalEngine, M04 RiskEngine,
      M05 ExecutionEngine, M06 ProtectionEngine
"""


class TestModuleInit:
    """初始化与配置"""
    # test_init_with_defaults          -- 默认参数初始化成功
    # test_init_with_custom_config     -- 自定义参数初始化成功
    # test_init_registers_bus_handlers -- 消息总线订阅正确
    pass


class TestHappyPath:
    """正常流程"""
    # test_process_valid_input         -- 正常输入产生正确输出
    # test_output_published_to_bus     -- 输出事件发布到 MessageBus
    # test_state_updated_correctly     -- 内部状态正确更新
    # test_redis_synced                -- Redis 同步 (如有)
    pass


class TestEdgeCases:
    """边界条件"""
    # test_zero_value_input            -- 零值输入
    # test_max_value_input             -- 极端大值
    # test_empty_collection            -- 空集合
    # test_duplicate_input             -- 重复输入幂等性
    pass


class TestErrorHandling:
    """异常处理"""
    # test_invalid_input_raises        -- 非法输入报错或拒绝
    # test_redis_failure_nonfatal      -- Redis 不可用不崩溃
    # test_partial_data_handled        -- 不完整数据安全处理
    pass


class TestConcurrency:
    """并发安全 (如适用)"""
    # test_concurrent_access_safe      -- 多线程访问安全
    # test_lock_contention_tolerable   -- 锁竞争可接受
    pass
```

---

## 4. 集成测试计划

### 4.1 端到端决策链路测试

```python
"""tests/integration/test_decision_pipeline.py

端到端测试: CandleEvent → Signal → RiskCheck → Order → TP/SL → DecisionStore

验证: 完整决策链路数据正确持久化到 DecisionStore 三表。
"""

import time
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from ztrade.core.events.market import CandleEvent
from ztrade.data.data_engine import DataEngine
from ztrade.execution.execution_engine import ExecutionEngine
from ztrade.execution.paper_executor import PaperExecutor
from ztrade.infra.cache import Cache
from ztrade.infra.clock import SimulatedClock
from ztrade.infra.decision_store import DecisionStore
from ztrade.infra.message_bus import LiveMessageBus
from ztrade.portfolio.portfolio import Portfolio
from ztrade.risk.risk_engine import RiskEngine
from ztrade.signal.signal_engine import SignalEngine


@pytest.fixture
def pipeline(tmp_db_path):
    """搭建完整管道 (无外部依赖)。"""
    clock = SimulatedClock()
    bus = LiveMessageBus()
    cache = Cache(exchange="integration_test", redis_client=None)
    cache.update_account({"balance": "10000", "used_margin": "0"})

    store = DecisionStore(db_path=tmp_db_path, node_id="test_live")

    data_engine = DataEngine(clock=clock, bus=bus, cache=cache)
    signal_engine = SignalEngine(clock=clock, bus=bus, cache=cache)
    risk_engine = RiskEngine(clock=clock, bus=bus, cache=cache)
    paper_executor = PaperExecutor(clock=clock, cache=cache)
    exec_engine = ExecutionEngine(
        clock=clock, bus=bus, cache=cache, executor=paper_executor,
    )
    portfolio = Portfolio(clock=clock, bus=bus, cache=cache)

    return {
        "clock": clock, "bus": bus, "cache": cache, "store": store,
        "data_engine": data_engine, "signal_engine": signal_engine,
        "risk_engine": risk_engine, "exec_engine": exec_engine,
        "portfolio": portfolio,
    }


class TestDecisionPipelineE2E:
    def test_signal_trace_persisted_after_signal(self, pipeline):
        """信号生成后, signal_traces 表有记录。"""
        # 触发策略信号 → 验证 store.list_signal_traces() 有结果
        pass  # 实现时填充

    def test_risk_trace_persisted_after_check(self, pipeline):
        """风控检查后, risk_check_traces 表有记录。"""
        pass

    def test_order_intent_persisted_after_execution(self, pipeline):
        """订单执行后, order_intents 表有记录。"""
        pass

    def test_full_trace_links_all_three_tables(self, pipeline):
        """完整链路: signal → risk → intent 通过 trace_id 关联。"""
        pass

    def test_denied_signal_has_no_order_intent(self, pipeline):
        """被拒绝的信号不应有 order_intents 记录。"""
        pass

    def test_reduced_quantity_reflected_in_intent(self, pipeline):
        """风控削减后, order_intents.approved_qty < requested_qty。"""
        pass
```

### 4.2 DecisionStore 并发读写测试

```python
"""tests/integration/test_concurrent_rw.py

并发测试: 1 写线程 + N 读线程同时操作 DecisionStore。

验证:
- 无 "database is locked" 错误
- 写入成功率 100%
- 读取一致性 (读到的数据不会半写)
"""

import threading
import time
import uuid
from decimal import Decimal

import pytest

from ztrade.core.decision_trace import MarketSnapshot, SignalTrace
from ztrade.infra.decision_store import DecisionStore, create_readonly_connection


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "concurrent_test.db")


class TestConcurrentReadWrite:
    def test_no_database_locked_errors(self, db_path):
        """1 写线程 + 4 读线程, 5 秒内无 locked 错误。"""
        store = DecisionStore(db_path=db_path, node_id="test")
        errors = {"write": [], "read": []}
        counts = {"write": 0, "read": 0}
        stop = threading.Event()

        def writer():
            while not stop.is_set():
                trace = SignalTrace(
                    trace_id=f"sig-{uuid.uuid4().hex[:8]}",
                    timestamp_ms=int(time.time() * 1000),
                    source="INTERNAL",
                    strategy_name="bench",
                    symbol="BTCUSDT",
                    direction="LONG",
                    market_snapshot=MarketSnapshot(
                        timestamp_ms=int(time.time() * 1000),
                        symbol="BTCUSDT",
                        current_price=Decimal("42000"),
                        bid_price=Decimal("41999"),
                        ask_price=Decimal("42001"),
                    ),
                )
                if store.save_signal_trace(trace):
                    counts["write"] += 1
                else:
                    errors["write"].append("save failed")

        def reader():
            conn = create_readonly_connection(db_path)
            while not stop.is_set():
                try:
                    rows = conn.execute(
                        "SELECT * FROM signal_traces ORDER BY timestamp_ms DESC LIMIT 100"
                    ).fetchall()
                    counts["read"] += 1
                except Exception as e:
                    errors["read"].append(str(e))
            conn.close()

        threads = [threading.Thread(target=writer)]
        threads += [threading.Thread(target=reader) for _ in range(4)]

        for t in threads:
            t.start()
        time.sleep(5)
        stop.set()
        for t in threads:
            t.join()

        store.close()

        assert len(errors["write"]) == 0, f"Write errors: {errors['write']}"
        assert len(errors["read"]) == 0, f"Read errors: {errors['read']}"
        assert counts["write"] > 0, "No writes completed"
        assert counts["read"] > 0, "No reads completed"

    def test_readonly_connection_cannot_write(self, db_path):
        """只读连接执行 INSERT 应该失败。"""
        _ = DecisionStore(db_path=db_path, node_id="test")
        conn = create_readonly_connection(db_path)
        with pytest.raises(Exception):
            conn.execute("INSERT INTO signal_traces (trace_id) VALUES ('test')")
        conn.close()

    def test_write_throughput_above_50_per_second(self, db_path):
        """写入吞吐 >= 50/s。"""
        store = DecisionStore(db_path=db_path, node_id="test")
        start = time.monotonic()
        count = 0
        while time.monotonic() - start < 2.0:
            trace = SignalTrace(
                trace_id=f"sig-{count:06d}",
                timestamp_ms=int(time.time() * 1000),
                source="INTERNAL",
                strategy_name="bench",
                symbol="BTCUSDT",
                direction="LONG",
                market_snapshot=MarketSnapshot(
                    timestamp_ms=int(time.time() * 1000),
                    symbol="BTCUSDT",
                    current_price=Decimal("42000"),
                    bid_price=Decimal("41999"),
                    ask_price=Decimal("42001"),
                ),
            )
            store.save_signal_trace(trace)
            count += 1
        elapsed = time.monotonic() - start
        throughput = count / elapsed
        store.close()
        assert throughput >= 50, f"Write throughput {throughput:.0f}/s < 50/s"
```

### 4.3 异常场景测试清单

| 场景 | 测试文件 | 验证点 |
|------|---------|--------|
| **行情延迟 >30s** | test_decision_pipeline.py | data_stale 告警写入 alert_history |
| **Redis 不可用** | test_signal_flow.py | TradingNode 继续运行, 仅 Redis sync 失败 |
| **DB 锁 5s** | test_concurrent_rw.py | busy_timeout 内重试成功 |
| **SQLite 文件损坏** | test_decision_store.py | DecisionStore 初始化时报错, 不静默忽略 |
| **网络断开** | test_websocket_snapshot.py | 降级到 HTTP 轮询 |
| **信号重复提交** | test_decision_store.py | INSERT OR REPLACE 保证幂等 |
| **风控全部拒绝** | test_risk_engine.py | RiskDecisionEvent.decision="DENIED", 无 OrderIntent |
| **交易所订单拒绝** | test_execution_engine.py | OrderIntent status → REJECTED, 状态历史完整 |
| **TP/SL 注册失败** | test_protection_engine.py | bracket_orders 记录 FAILED 状态 |
| **Command 超时** | test_command_handler.py | BLPOP 超时返回 None, 不崩溃 |

---

## 5. 性能基准测试

### 5.1 DecisionStore 基准

```python
"""tests/benchmark/bench_decision_store.py

运行: pytest tests/benchmark/bench_decision_store.py -v -s
"""

import time
import uuid
from decimal import Decimal

import pytest

from ztrade.core.decision_trace import MarketSnapshot, SignalTrace
from ztrade.infra.decision_store import DecisionStore


@pytest.fixture
def store(tmp_path):
    s = DecisionStore(db_path=str(tmp_path / "bench.db"), node_id="bench")
    yield s
    s.close()


class TestBenchmarkWrite:
    def test_single_insert_latency(self, store):
        """单条 INSERT 延迟 (P95 < 5ms)。"""
        latencies = []
        for i in range(200):
            trace = SignalTrace(
                trace_id=f"sig-{i:06d}",
                timestamp_ms=1_700_000_000_000 + i,
                source="INTERNAL",
                strategy_name="bench",
                symbol="BTCUSDT",
                direction="LONG",
                market_snapshot=MarketSnapshot(
                    timestamp_ms=1_700_000_000_000 + i,
                    symbol="BTCUSDT",
                    current_price=Decimal("42000"),
                    bid_price=Decimal("41999"),
                    ask_price=Decimal("42001"),
                ),
            )
            start = time.perf_counter()
            store.save_signal_trace(trace)
            latencies.append((time.perf_counter() - start) * 1000)

        latencies.sort()
        p95 = latencies[int(len(latencies) * 0.95)]
        avg = sum(latencies) / len(latencies)
        print(f"\n  Write latency: avg={avg:.2f}ms, P95={p95:.2f}ms")
        assert p95 < 5.0, f"P95 write latency {p95:.2f}ms > 5ms"


class TestBenchmarkRead:
    def test_indexed_select_latency(self, store):
        """索引 SELECT 延迟 (P95 < 10ms)。"""
        # 预填充数据
        for i in range(1000):
            trace = SignalTrace(
                trace_id=f"sig-{i:06d}",
                timestamp_ms=1_700_000_000_000 + i * 1000,
                source="INTERNAL",
                strategy_name="bench",
                symbol="BTCUSDT",
                direction="LONG",
                market_snapshot=MarketSnapshot(
                    timestamp_ms=1_700_000_000_000 + i * 1000,
                    symbol="BTCUSDT",
                    current_price=Decimal("42000"),
                    bid_price=Decimal("41999"),
                    ask_price=Decimal("42001"),
                ),
            )
            store.save_signal_trace(trace, node_id="binance_live")

        # 测试读取延迟
        latencies = []
        for _ in range(200):
            start = time.perf_counter()
            store.list_signal_traces(symbol="BTCUSDT", limit=100)
            latencies.append((time.perf_counter() - start) * 1000)

        latencies.sort()
        p95 = latencies[int(len(latencies) * 0.95)]
        avg = sum(latencies) / len(latencies)
        print(f"\n  Read latency: avg={avg:.2f}ms, P95={p95:.2f}ms")
        assert p95 < 10.0, f"P95 read latency {p95:.2f}ms > 10ms"


class TestBenchmarkJoin:
    def test_three_table_join_latency(self, store):
        """三表 JOIN + LIMIT 100 延迟 (P95 < 50ms)。"""
        # 预填充三表关联数据
        for i in range(500):
            trace = SignalTrace(
                trace_id=f"sig-{i:06d}",
                timestamp_ms=1_700_000_000_000 + i * 1000,
                source="INTERNAL",
                strategy_name="bench",
                symbol="BTCUSDT",
                direction="LONG",
                market_snapshot=MarketSnapshot(
                    timestamp_ms=1_700_000_000_000 + i * 1000,
                    symbol="BTCUSDT",
                    current_price=Decimal("42000"),
                    bid_price=Decimal("41999"),
                    ask_price=Decimal("42001"),
                ),
            )
            store.save_signal_trace(trace, node_id="binance_live")

        # 测试 JOIN 查询延迟
        latencies = []
        for _ in range(100):
            start = time.perf_counter()
            store._conn.execute(
                """SELECT s.trace_id, s.timestamp_ms, s.symbol,
                          r.final_decision, o.status
                   FROM signal_traces s
                   LEFT JOIN risk_check_traces r ON s.trace_id = r.trace_id
                   LEFT JOIN order_intents o ON s.trace_id = o.signal_id
                   WHERE s.node_id = ?
                   ORDER BY s.timestamp_ms DESC LIMIT 100""",
                ("binance_live",),
            ).fetchall()
            latencies.append((time.perf_counter() - start) * 1000)

        latencies.sort()
        p95 = latencies[int(len(latencies) * 0.95)]
        avg = sum(latencies) / len(latencies)
        print(f"\n  JOIN latency: avg={avg:.2f}ms, P95={p95:.2f}ms")
        assert p95 < 50.0, f"P95 JOIN latency {p95:.2f}ms > 50ms"
```

---

## 6. 验证清单模板

### 6.1 通用模块验证清单

每个模块设计文档末尾必须包含以下格式的验证清单:

```markdown
## 验证清单

### 功能验证
- [ ] {功能点1}: {预期行为} → {可量化验证方法}
- [ ] {功能点2}: {预期行为} → {可量化验证方法}
...

### 并发/性能验证 (如适用)
- [ ] {性能指标}: {目标值} → {测试方法}
...

### 迁移/兼容验证 (如适用)
- [ ] {迁移步骤}: {预期结果} → {回归验证}
...
```

### 6.2 各模块验证清单

#### M01 基础设施层

| # | 检查点 | 预期结果 | 验证方法 |
|---|--------|---------|---------|
| 1 | `make_node_id("binance", "live")` | `"binance_live"` | unit test |
| 2 | `parse_node_id("binance_live")` | `("binance", TradingMode.LIVE)` | unit test |
| 3 | `CacheKey.account("binance_live")` | `"state:binance_live:account"` | unit test |
| 4 | `CacheKey.position("binance_live", "macro", "BTC")` | `"state:binance_live:position:macro:BTC"` | unit test |
| 5 | `CacheKey.config_risk("binance_live")` | `"config:binance_live:risk"` | unit test |
| 6 | RuntimeConfig 旧 key 迁移 | 旧 key 数据完整迁移到新 key | unit test + mock Redis |
| 7 | `deps.get_node_or_404("binance", "live")` | 找到已注册节点 | unit test |
| 8 | 所有新增枚举可序列化 | `.value` 返回字符串 | unit test |
| 9 | 所有 Redis key 前缀正确 | `state:{node_id}:` 格式 | integration test |

#### M02 DataEngine

| # | 检查点 | 预期结果 | 验证方法 |
|---|--------|---------|---------|
| 1 | 收到 CandleEvent 后写入 Cache | `cache.get_candles()` 有数据 | unit test |
| 2 | 只处理 `is_closed=True` 的 K线 | 未关闭 K线不触发策略 | unit test |
| 3 | ts_close 写入 Redis candle HASH | HGET 返回正确时间戳 | unit test + mock Redis |
| 4 | MAX_CANDLE_BARS 限制生效 | 超出部分被裁剪 | unit test (已有) |
| 5 | 多品种多周期隔离 | BTCUSDT/1m 和 ETHUSDT/5m 独立 | unit test (已有) |

#### M03 SignalEngine

| # | 检查点 | 预期结果 | 验证方法 |
|---|--------|---------|---------|
| 1 | 策略注册成功 | `strategy_id in _strategies` | unit test |
| 2 | 信号生成后发布到 MessageBus | bus 订阅者收到 SignalEvent | integration test (已有) |
| 3 | 每个 K线/策略/品种最多 1 个信号 | 重复 K线不重复触发 | unit test |
| 4 | R0 预检: 无 stop_loss 的信号被拒 | 返回 REJECT | unit test |
| 5 | R0 预检: 方向与持仓冲突被拒 | 返回 REJECT | unit test |
| 6 | SignalTrace 写入 DecisionStore | `store.get_signal_trace()` 有数据 | integration test |

#### M04 RiskEngine

| # | 检查点 | 预期结果 | 验证方法 |
|---|--------|---------|---------|
| 1 | R1 日亏损 >= 5% 触发 HALTED | engine_state == HALTED | unit test (已有) |
| 2 | R1 HALTED 后 70% 自动恢复 | engine_state == READY | unit test |
| 3 | R2 单笔风险超限 → 数量削减 | adjusted_qty < original_qty | unit test (已有) |
| 4 | R4 品种日亏损 → 硬拒绝 | outcome == REJECT | unit test (已有) |
| 5 | R7 杠杆超限 → 硬拒绝 | outcome == REJECT | unit test (已有) |
| 6 | R8 清算距离 → 仅告警 | outcome == ALERT | unit test (已有) |
| 7 | 4 Phase 执行顺序 | fail-fast → reduction → validation → alert | integration test |
| 8 | RiskCheckTrace 写入 DecisionStore | `store.get_risk_check_trace()` 有数据 | integration test |
| 9 | 风控参数热加载 | Redis config 变更后生效 | integration test |

#### M05 ExecutionEngine

| # | 检查点 | 预期结果 | 验证方法 |
|---|--------|---------|---------|
| 1 | APPROVED 信号提交到交易所 | PaperExecutor._pending 有订单 | integration test (已有) |
| 2 | 订单填充后 OrderIntent → FILLED | intent.status == FILLED | unit test |
| 3 | 交易所拒绝后 OrderIntent → REJECTED | intent.status == REJECTED | unit test |
| 4 | 部分成交 → PARTIAL_FILLED | intent.filled_qty < approved_qty | unit test |
| 5 | OrderIntent 写入 DecisionStore | 三表关联完整 | integration test |
| 6 | 幂等性: 重复订单不重复提交 | 第二次提交被忽略 | unit test |

#### M06 ProtectionEngine

| # | 检查点 | 预期结果 | 验证方法 |
|---|--------|---------|---------|
| 1 | 订单填充后注册 TP/SL | bracket_orders 有记录 | unit test |
| 2 | TP 触发 → triggered_order="TP" | bracket 状态正确 | unit test |
| 3 | SL 触发 → triggered_order="SL" | bracket 状态正确 | unit test |
| 4 | bracket 写入 Redis HASH | HGET 返回正确数据 | unit test + mock Redis |
| 5 | 距离百分比实时计算 | distance_tp_pct, distance_sl_pct 数值正确 | unit test (已有) |

#### M07 DecisionStore

| # | 检查点 | 预期结果 | 验证方法 |
|---|--------|---------|---------|
| 1 | WAL 模式启用 | PRAGMA journal_mode → "wal" | unit test |
| 2 | node_id 迁移幂等 | 多次启动不报错 | unit test |
| 3 | signal_traces CRUD | save/get/list 正常 | unit test |
| 4 | risk_check_traces CRUD | save/get 正常 | unit test |
| 5 | order_intents CRUD | save/get/list 正常 | unit test |
| 6 | alert_history CRUD | save/list/update_status 正常 | unit test |
| 7 | get_full_trace 四表 JOIN | 返回完整链路 | unit test |
| 8 | 只读连接不可写 | INSERT 抛异常 | unit test |
| 9 | 并发 1W+4R 无 locked | 5 秒无错误 | integration test |
| 10 | 写吞吐 >= 50/s | benchmark 通过 | benchmark test |
| 11 | 读吞吐 >= 1000/s | benchmark 通过 | benchmark test |
| 12 | JOIN 延迟 P95 < 50ms | benchmark 通过 | benchmark test |
| 13 | CSV 导出正确 | 文件行数匹配 | unit test |
| 14 | 数据清理按保留期删除 | 旧数据被删, 新数据保留 | unit test |

#### M08 CommandHandler

| # | 检查点 | 预期结果 | 验证方法 |
|---|--------|---------|---------|
| 1 | BLPOP 超时返回 None | 不崩溃 | unit test |
| 2 | PAUSE 命令执行 | 节点状态 → PAUSED | unit test (已有) |
| 3 | RESUME 命令执行 | 节点状态 → RUNNING | unit test (已有) |
| 4 | CLOSE_POSITION 新命令 | 调用 ExecutionEngine 平仓 | unit test |
| 5 | STOP_STRATEGY 新命令 | 调用 SignalEngine 停止策略 | unit test |
| 6 | 未知命令被忽略 | 日志记录, 不崩溃 | unit test |

#### M09 WebAPI

| # | 检查点 | 预期结果 | 验证方法 |
|---|--------|---------|---------|
| 1 | 所有端点返回 `{code, message, data}` 格式 | 响应格式统一 | unit test |
| 2 | `mode` 查询参数路由正确 | `?mode=live` 访问 live 节点 | unit test |
| 3 | 节点不存在返回 404 | `{"code": 404, ...}` | unit test (已有) |
| 4 | GET /decisions/traces?node_id= | 按 node_id 过滤 | unit test |
| 5 | WebSocket 连接建立 | 收到 snapshot 消息 | integration test |
| 6 | WebSocket 断线后重连 | 重新收到 snapshot | integration test |

---

## 7. CI/CD 集成建议

### 7.1 测试命令

```bash
# 全部单元测试
pytest tests/unit/ -v --tb=short

# 全部集成测试
pytest tests/integration/ -v --tb=short

# 覆盖率报告
pytest tests/unit/ --cov=ztrade --cov-report=term-missing

# 仅运行 DecisionStore 相关测试
pytest tests/unit/test_decision_store.py tests/integration/test_concurrent_rw.py -v

# 性能基准 (手动)
pytest tests/benchmark/ -v -s
```

### 7.2 CI Pipeline 建议

```yaml
# .github/workflows/test.yml (参考)
test:
  steps:
    - run: pytest tests/unit/ -v --tb=short --cov=ztrade --cov-fail-under=70
    - run: pytest tests/integration/ -v --tb=short
```

### 7.3 覆盖率目标

| 模块 | 目标覆盖率 | 说明 |
|------|-----------|------|
| `ztrade/core/` | >= 90% | 核心数据模型和枚举 |
| `ztrade/infra/` | >= 80% | 基础设施 (Redis 相关代码 Mock 覆盖) |
| `ztrade/risk/` | >= 90% | 风控规则必须高覆盖 |
| `ztrade/signal/` | >= 70% | 策略逻辑, 部分边界难覆盖 |
| `ztrade/execution/` | >= 75% | 订单执行, 交易所交互 Mock |
| `ztrade/webapi/` | >= 75% | API 路由, TestClient 覆盖 |
| **整体** | >= 70% | 最低标准 |

---

## 8. Mock Redis 最佳实践

### 8.1 推荐的 Mock 方式

```python
# 方式 1: unittest.mock.MagicMock (适合大多数场景)
from unittest.mock import MagicMock

mock_redis = MagicMock()
mock_redis.hgetall.return_value = {"balance": "10000"}
cache = Cache(exchange="test", redis_client=mock_redis)

# 方式 2: 带状态的 Mock (适合验证写入)
mock_redis = MagicMock()
_data = {}
mock_redis.hset.side_effect = lambda k, f, v: _data.setdefault(k, {}).__setitem__(f, v)
mock_redis.hgetall.side_effect = lambda k: _data.get(k, {})

# 方式 3: Redis 不可用 (测试降级)
mock_redis = MagicMock()
mock_redis.hgetall.side_effect = Exception("Redis connection refused")
```

### 8.2 不建议使用真实 Redis

- 单元测试不应依赖 Redis 服务
- 集成测试可以用 Mock Redis 覆盖大部分场景
- 如果需要真实 Redis, 使用 `pytest.mark.skipif` 标记并在 CI 中可选运行

---

## 9. 测试编写原则

1. **每个测试只验证一件事**: 一个 `test_` 函数对应一个断言场景
2. **测试名称即文档**: `test_r1_reject_at_limit` 比 `test_r1_case2` 好
3. **避免测试间依赖**: 每个测试独立运行, 不依赖执行顺序
4. **使用 factories 而非硬编码**: `candle_factory()` 比手写 CandleEvent 好
5. **边界值优先**: 0, 负数, 精确等于阈值, 超大值
6. **Mock 只 Mock 外部**: Mock Redis/交易所 API, 不 Mock 内部业务逻辑
7. **断言明确**: `assert result.outcome == RuleOutcome.REJECT` 比 `assert result` 好
8. **性能测试有下限**: `assert throughput >= 50` 而非 `assert throughput > 0`
