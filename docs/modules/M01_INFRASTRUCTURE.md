# 模块 ① 基础设施层 — 可执行技术方案

**模块编号**: M01
**依赖**: 无（所有其他模块依赖本模块）
**被依赖**: M02-M10 全部模块
**预估工时**: 3-4h
**涉及文件**: 7 个修改 + 1 个新建

---

## 1. 模块在系统中的位置

```
┌─────────────────────────────────────────────────────────┐
│                    TradingNode                          │
│  ┌───────────┐  ┌──────────┐  ┌──────────────────────┐ │
│  │ DataEngine│  │SignalEng  │  │ ExecutionEngine      │ │
│  │ (M02)     │  │ (M03)    │  │ (M05)                │ │
│  └─────┬─────┘  └────┬─────┘  └──────────┬───────────┘ │
│        │              │                   │             │
│  ══════╪══════════════╪═══════════════════╪═══════════  │
│  ║  ┌──┴──────────────┴───────────────────┴────────┐ ║ │
│  ║  │         M01 基础设施层                        │ ║ │
│  ║  │  ┌─────────┐ ┌────────┐ ┌─────────────────┐  │ ║ │
│  ║  │  │NodeID   │ │CacheKey│ │ Enums/Constants │  │ ║ │
│  ║  │  │Registry │ │Manager │ │ (全局共享)       │  │ ║ │
│  ║  │  └────┬────┘ └───┬────┘ └────────┬────────┘  │ ║ │
│  ║  │       │          │               │            │ ║ │
│  ║  │  ┌────┴──────────┴───────────────┴────────┐   │ ║ │
│  ║  │  │              Redis Layer               │   │ ║ │
│  ║  │  │  state:* | cmd:* | config:* | pub:*    │   │ ║ │
│  ║  │  └────────────────────────────────────────┘   │ ║ │
│  ║  └───────────────────────────────────────────────┘ ║ │
│  ══════════════════════════════════════════════════════  │
└─────────────────────────────────────────────────────────┘
```

**职责边界**:
- 定义 `node_id` 生成规则，提供全局唯一节点标识
- 定义所有 Redis key 模式，统一 key 生成入口
- 定义所有跨模块共享的枚举和常量
- 提供节点注册/发现机制（WebAPI 层依赖）

**不负责**:
- 具体业务逻辑（由各 Engine 模块负责）
- Redis 连接管理（由 TradingNode 启动时创建）
- 数据序列化/反序列化（由 Cache 类负责，属 M02+ 范畴）

---

## 2. 业务流程

### 2.1 Node ID 生命周期

```
程序启动
  │
  ▼
TradingNode.__init__(exchange="binance", mode="live")
  │
  ├─ 生成 node_id = "binance_live"
  │
  ├─ 初始化 Cache(node_id="binance_live", redis=...)
  │     └─ CacheKey 全部方法以 node_id 为前缀
  │
  ├─ 初始化 CommandHandler(node_id="binance_live", redis=...)
  │     └─ 监听 cmd:binance_live
  │
  ├─ 初始化 RuntimeConfig(node_id="binance_live", redis=...)
  │     └─ 读写 config:binance_live:risk
  │     └─ 首次启动：检测旧 key ztrade:runtime_config:binance → 迁移
  │
  ├─ 注册到 WebAPI: deps.register_node("binance_live", self)
  │
  ├─ 启动心跳: 每 10s 写 state:binance_live HASH
  │
  └─ RUNNING
        │
        ▼
      程序停止
        │
        ├─ deps.unregister_node("binance_live")
        ├─ 清理 Redis: DEL state:binance_live
        └─ STOPPED
```

### 2.2 RuntimeConfig 迁移流程（一次性）

```
RuntimeConfig.__init__()
  │
  ├─ 新 key = "config:binance_live:risk"
  ├─ 旧 key = "ztrade:runtime_config:binance"
  │
  ├─ EXISTS 新 key?
  │   ├─ YES → HGETALL 新 key → 加载到内存 → 结束
  │   └─ NO  → EXISTS 旧 key?
  │            ├─ YES → HGETALL 旧 key → HMSET 新 key → DEL 旧 key → 结束
  │            └─ NO  → 使用 DEFAULTS → HMSET 新 key → 结束
  │
  └─ 日志记录迁移行为
```

---

## 3. 枚举与常量定义

### 3.1 新建文件: `ztrade/core/enums.py`

> 当前枚举散落在 6+ 个文件中，新建统一入口文件。**不移动**原有定义（避免大范围 import 改动），仅 **re-export + 补充缺失枚举**。

```python
"""ztrade/core/enums.py

统一枚举定义入口。
- 已有枚举: 从原模块 re-export（保持向后兼容）
- 新增枚举: 在此定义
"""

from __future__ import annotations

from enum import Enum

# ── Re-export 已有枚举（不改原文件，不改已有 import）──────────
from ztrade.core.events.market import Interval, SignalType
from ztrade.core.events.risk import RiskDecision
from ztrade.core.events.system import AlertLevel
from ztrade.core.events.order import OrderEvent           # 非 Enum，但常用
from ztrade.core.entities.position import PositionSide
from ztrade.core.entities.order import OrderStatus
from ztrade.core.decision_trace import IntentStatus
from ztrade.trading_node.node import NodeState
from ztrade.infra.connection_manager import ConnectionStatus


# ── 新增: 交易模式 ──────────────────────────────────────────
class TradingMode(str, Enum):
    """交易模式，用于构成 node_id"""
    LIVE = "live"
    PAPER = "paper"


# ── 新增: 风控引擎状态 ──────────────────────────────────────
class EngineState(str, Enum):
    """RiskEngine 运行状态"""
    READY = "READY"
    HALTED = "HALTED"


# ── 新增: 平仓原因 ──────────────────────────────────────────
class CloseReason(str, Enum):
    """头寸关闭原因，写入 order_intents / 日志"""
    TP = "TP"                    # 止盈触发
    SL = "SL"                    # 止损触发
    R1_HALT = "R1_halt"          # R1 日亏损熔断强平
    R5_MARGIN = "R5_margin"      # R5 保证金超限强平
    MANUAL = "manual"            # 用户手动平仓
    STRATEGY_EXIT = "strategy_exit"  # 策略主动 EXIT 信号


# ── 新增: 命令类型 ───────────────────────────────────────────
class CommandType(str, Enum):
    """WebAPI / AI 下发到 TradingNode 的命令"""
    SHUTDOWN = "SHUTDOWN"
    RESTART = "RESTART"
    PAUSE = "PAUSE"
    RESUME = "RESUME"
    PING = "PING"
    CLOSE_POSITION = "CLOSE_POSITION"    # 新增: 手动平仓
    STOP_STRATEGY = "STOP_STRATEGY"      # 新增: 停止策略


# ── 新增: 告警类型 ───────────────────────────────────────────
class AlertType(str, Enum):
    """告警分类，用于 alert_history.type"""
    DATA_STALE = "data_stale"
    RISK_TRIGGER = "risk_trigger"
    NODE_DEGRADED = "node_degraded"
    ORDER_FAILED = "order_failed"
    SYSTEM_ERROR = "system_error"


# ── 新增: 告警严重级别 ──────────────────────────────────────
class AlertSeverity(str, Enum):
    """告警严重度，用于 alert_history.severity"""
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


# ── 新增: 告警状态 ───────────────────────────────────────────
class AlertStatus(str, Enum):
    """告警处理状态"""
    ACTIVE = "active"
    ACKNOWLEDGED = "acknowledged"
    DISMISSED = "dismissed"


# ── 新增: AI Tier ────────────────────────────────────────────
class AITier(int, Enum):
    """AI 自主级别"""
    TIER1 = 1    # 静默执行（日志/分析）
    TIER2 = 2    # 建议卡片（需用户确认或超时降级）
    TIER3 = 3    # 强制确认（30min 过期）


# ── 新增: 止盈止损状态 ──────────────────────────────────────
class BracketStatus(str, Enum):
    """TP/SL 订单状态"""
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    TRIGGERED = "TRIGGERED"
    FAILED = "FAILED"
    CANCELED = "CANCELED"


# ── 新增: 风控规则 ID ────────────────────────────────────────
class RiskRule(str, Enum):
    """风控规则标识，用于 triggered_rules 数组"""
    R0 = "R0"    # FilterChain 预检
    R1 = "R1"    # 日亏损熔断
    R2 = "R2"    # 单笔风险
    R3 = "R3"    # 品种仓位
    R4 = "R4"    # 品种日亏损
    R5 = "R5"    # 保证金使用
    R6 = "R6"    # 同向敞口
    R7 = "R7"    # 最大杠杆
    R8 = "R8"    # 清算距离


# ── 新增: 审计日志 actor 类型 ────────────────────────────────
class ActorType(str, Enum):
    """操作发起者类型，用于审计日志"""
    USER = "user"
    AI = "ai"
    SYSTEM = "system"


# ── 新增: 审计日志事件类型 ──────────────────────────────────
class AuditEventType(str, Enum):
    """审计事件分类"""
    CONFIG_CHANGE = "config_change"
    COMMAND = "command"
    RISK_OVERRIDE = "risk_override"
    MANUAL_CLOSE = "manual_close"
    AI_SUGGESTION = "ai_suggestion"
    AI_ACTION = "ai_action"


__all__ = [
    # 已有
    "Interval", "SignalType", "RiskDecision", "AlertLevel",
    "PositionSide", "OrderStatus", "IntentStatus", "NodeState",
    "ConnectionStatus",
    # 新增
    "TradingMode", "EngineState", "CloseReason", "CommandType",
    "AlertType", "AlertSeverity", "AlertStatus", "AITier",
    "BracketStatus", "RiskRule", "ActorType", "AuditEventType",
]
```

### 3.2 全局常量: `ztrade/core/constants.py`

```python
"""ztrade/core/constants.py

全局常量定义。运行时不可变。
"""

# ── Node ─────────────────────────────────────────────────────
HEARTBEAT_INTERVAL_S: int = 10
HEARTBEAT_TTL_S: int = 60
SHUTDOWN_TIMEOUT_S: int = 45

# ── Redis ────────────────────────────────────────────────────
BLPOP_TIMEOUT_S: int = 1

# ── Cache ────────────────────────────────────────────────────
MAX_CANDLE_BARS: int = 500
ORDER_TERMINAL_TTL_S: int = 86400   # 24h

TERMINAL_ORDER_STATUSES: frozenset[str] = frozenset({
    "FILLED", "CANCELED", "EXPIRED", "REJECTED", "DENIED",
})

# ── Risk ─────────────────────────────────────────────────────
R1_AUTO_RECOVERY_RATIO: float = 0.7   # HALTED 恢复阈值 = R1_limit * 0.7
R7_MAX_LEVERAGE: int = 10             # v1 硬编码

# ── WebSocket ────────────────────────────────────────────────
WS_SNAPSHOT_INTERVAL_S: float = 2.0

# ── DecisionStore ────────────────────────────────────────────
SQLITE_BUSY_TIMEOUT_MS: int = 5000

# ── Audit ────────────────────────────────────────────────────
AUDIT_LOG_DIR: str = "data/audit_logs"
```

---

## 4. Redis Key 设计

### 4.1 CacheKey 类重构

**当前代码** (`cache.py:39-67`): 参数为 `exchange: str`
**目标**: 参数统一为 `node_id: str`

```python
"""ztrade/infra/cache.py — CacheKey 类重构"""


class CacheKey:
    """Redis key 生成器。

    命名规范: {namespace}:{node_id}:{resource}[:{identifier}]
    - namespace: state | cmd | config | pub
    - node_id:   {exchange}_{mode}，如 binance_live
    - resource:  account | position | order | candle | bracket | risk
    - identifier: 可选，如 symbol、client_order_id

    使用示例:
        key = CacheKey.account("binance_live")
        # => "state:binance_live:account"
    """

    # ── state 命名空间 ───────────────────────────────────────

    @staticmethod
    def state(node_id: str) -> str:
        """节点心跳/状态 HASH"""
        return f"state:{node_id}"

    @staticmethod
    def account(node_id: str) -> str:
        """账户信息 HASH: balance, used_margin, unrealized_pnl, realized_pnl_today, daily_pnl"""
        return f"state:{node_id}:account"

    @staticmethod
    def position(node_id: str, strategy_id: str, instrument_id: str) -> str:
        """持仓 HASH: quantity, avg_entry_price, realized_pnl, ..."""
        return f"state:{node_id}:position:{strategy_id}:{instrument_id}"

    @staticmethod
    def position_pattern(node_id: str) -> str:
        """SCAN 模式: 获取所有持仓 key"""
        return f"state:{node_id}:position:*"

    @staticmethod
    def order(node_id: str, client_order_id: str) -> str:
        """订单 HASH: symbol, side, quantity, filled_qty, status, filled_price"""
        return f"state:{node_id}:order:{client_order_id}"

    @staticmethod
    def order_pattern(node_id: str) -> str:
        """SCAN 模式: 获取所有活跃订单 key"""
        return f"state:{node_id}:order:*"

    @staticmethod
    def candle(node_id: str, symbol: str, interval: str) -> str:
        """K线 HASH: open, high, low, close, volume, ts_open, ts_close"""
        return f"state:{node_id}:candle:{symbol}:{interval}"

    @staticmethod
    def bracket(node_id: str, position_id: str) -> str:
        """止盈止损 HASH: tp_price, sl_price, tp_status, sl_status, ..."""
        return f"state:{node_id}:bracket:{position_id}"

    @staticmethod
    def bracket_pattern(node_id: str) -> str:
        """SCAN 模式: 获取所有 bracket key"""
        return f"state:{node_id}:bracket:*"

    # ── cmd 命名空间 ─────────────────────────────────────────

    @staticmethod
    def cmd(node_id: str) -> str:
        """命令队列 LIST"""
        return f"cmd:{node_id}"

    @staticmethod
    def cmd_reply(node_id: str) -> str:
        """命令回复 LIST"""
        return f"cmd:{node_id}:reply"

    # ── config 命名空间 ──────────────────────────────────────

    @staticmethod
    def config_risk(node_id: str) -> str:
        """风控参数 HASH: max_daily_loss_pct, single_risk_pct, ..."""
        return f"config:{node_id}:risk"

    # ── pub 命名空间 ─────────────────────────────────────────

    @staticmethod
    def pub_alert(node_id: str) -> str:
        """告警 Pub/Sub 频道（唯一保留的频道）"""
        return f"pub:{node_id}:alert"
```

### 4.2 Redis Key 完整一览

| # | Key 模式 | 类型 | TTL | 写入方 | 读取方 |
|---|---------|------|-----|--------|--------|
| 1 | `state:{node_id}` | HASH | 60s | TradingNode._heartbeat_loop | WebSocket snapshot, GET /nodes |
| 2 | `state:{node_id}:account` | HASH | — | Portfolio._on_position_update | WebSocket snapshot, GET /risk |
| 3 | `state:{node_id}:position:{sid}:{iid}` | HASH | — | Portfolio._on_order_event | WebSocket snapshot, GET /positions |
| 4 | `state:{node_id}:order:{coid}` | HASH | — | ExecutionEngine._on_order_event | GET /positions/detail |
| 5 | `state:{node_id}:candle:{sym}:{itv}` | HASH | — | DataEngine._store_candle | GET /market/candles, freshness 检测 |
| 6 | `state:{node_id}:bracket:{pid}` | HASH | — | ProtectionEngine.register_protection | WebSocket snapshot, GET /positions |
| 7 | `cmd:{node_id}` | LIST | — | WebAPI POST /command | TradingNode._cmd_loop BLPOP |
| 8 | `config:{node_id}:risk` | HASH | — | WebAPI PUT /config | RiskEngine (启动时 + 热加载) |
| 9 | `pub:{node_id}:alert` | Pub/Sub | — | AlertPublisher | WebAPI Redis→WS bridge |

### 4.3 各 Key 的 HASH 字段明细

**state:{node_id}** — 心跳/节点状态
```
{
    "state":            "RUNNING",       # NodeState 枚举值
    "exchange":         "binance",
    "mode":             "live",
    "heartbeat_ms":     1740481920000,   # 最近心跳时间戳
    "start_time_ms":    1740395520000,   # 节点启动时间
    "symbols":          "[\"BTCUSDT\",\"ETHUSDT\"]",  # JSON 数组
    "engine_state":     "READY",         # EngineState: READY | HALTED
    "connections":      "{\"market_ws\":\"connected\",\"private_ws\":\"connected\",\"redis\":\"connected\"}"
}
```

**state:{node_id}:account** — 账户
```
{
    "balance":              "10000.00",
    "used_margin":          "6500.00",
    "unrealized_pnl":       "150.00",
    "realized_pnl_today":   "50.00",
    "daily_pnl":            "-200.00"   # 合并原 daily_pnl:{symbol} → 汇总值
}
```

**state:{node_id}:position:{strategy_id}:{instrument_id}** — 持仓
```
{
    "position_id":      "pos_abc123",
    "quantity":         "0.5",
    "side":             "LONG",
    "avg_entry_price":  "42500.00",
    "realized_pnl":     "0.00",
    "is_closed":        "false",
    "signal_id":        "sig_xyz789",
    "opened_at_ms":     "1740481920000",
    "close_reason":     ""              # CloseReason 枚举值，关闭时写入
}
```

**state:{node_id}:candle:{symbol}:{interval}** — 最新K线
```
{
    "open":       "42500.00",
    "high":       "42800.00",
    "low":        "42400.00",
    "close":      "42750.00",
    "volume":     "1234.56",
    "ts_open":    "1740481860000",
    "ts_close":   "1740481920000"     # 关键字段: 数据新鲜度检测依据
}
```

**state:{node_id}:bracket:{position_id}** — 止盈止损
```
{
    "tp_price":             "45000.00",
    "tp_order_id":          "tp_123",
    "tp_status":            "ACTIVE",     # BracketStatus 枚举值
    "sl_price":             "40000.00",
    "sl_order_id":          "sl_456",
    "sl_status":            "ACTIVE",
    "current_distance_tp_pct": "5.15",
    "current_distance_sl_pct": "6.54"
}
```

**config:{node_id}:risk** — 风控参数
```
{
    "max_daily_loss_pct":       "5.0",    # R1
    "single_risk_pct":          "2.0",    # R2
    "max_symbol_position_pct":  "30.0",   # R3
    "symbol_daily_loss_pct":    "3.0",    # R4
    "max_margin_utilization":   "80.0",   # R5
    "same_dir_exposure_pct":    "50.0"    # R6
}
```

---

## 5. 代码框架

### 5.1 node_id 生成与验证

```python
# ztrade/core/node_id.py（新建）

"""Node ID 生成与验证工具。

node_id 格式: {exchange}_{mode}
示例: binance_live, binance_paper, okx_live

规则:
- exchange: 小写字母 + 数字, 2-20 字符
- mode: 必须是 TradingMode 枚举值
- node_id 在单进程内唯一（不允许同时运行两个 binance_live）
"""

from __future__ import annotations

import re
from ztrade.core.enums import TradingMode

_EXCHANGE_PATTERN = re.compile(r"^[a-z][a-z0-9]{1,19}$")


def make_node_id(exchange: str, mode: str) -> str:
    """生成 node_id。

    Args:
        exchange: 交易所名称，如 "binance"
        mode: 交易模式，如 "live" 或 "paper"

    Returns:
        node_id，如 "binance_live"

    Raises:
        ValueError: exchange 或 mode 格式不合法
    """
    exchange = exchange.lower().strip()
    if not _EXCHANGE_PATTERN.match(exchange):
        raise ValueError(f"Invalid exchange name: {exchange!r}")

    trading_mode = TradingMode(mode.lower().strip())  # ValueError if invalid

    return f"{exchange}_{trading_mode.value}"


def parse_node_id(node_id: str) -> tuple[str, TradingMode]:
    """解析 node_id 为 (exchange, mode)。

    Args:
        node_id: 如 "binance_live"

    Returns:
        ("binance", TradingMode.LIVE)

    Raises:
        ValueError: 格式不合法
    """
    parts = node_id.rsplit("_", 1)
    if len(parts) != 2:
        raise ValueError(f"Invalid node_id format: {node_id!r}")

    exchange, mode_str = parts
    if not _EXCHANGE_PATTERN.match(exchange):
        raise ValueError(f"Invalid exchange in node_id: {exchange!r}")

    return exchange, TradingMode(mode_str)
```

### 5.2 TradingNode.__init__ 改造

```python
# ztrade/trading_node/node.py — __init__ 改造部分

# 当前代码 (line 68-76):
#   self._exchange = exchange
#   self._mode = mode

# 改为:
from ztrade.core.node_id import make_node_id

class TradingNode:
    def __init__(
        self,
        exchange: str,
        mode: str = "paper",
        redis_client: Optional[Any] = None,
        config: Optional[TradingConfig] = None,
    ) -> None:
        self._exchange = exchange
        self._mode = mode
        self._node_id = make_node_id(exchange, mode)   # ← 新增

        # ...原有逻辑...

        # 以下初始化全部使用 self._node_id 代替 self._exchange:
        # self._cache = Cache(self._node_id, redis_client)            # 原: Cache(exchange, ...)
        # self._command_handler = CommandHandler(self._node_id, ...)   # 原: CommandHandler(exchange, ...)
        # self._runtime_config = RuntimeConfig(node_id=self._node_id)  # 原: RuntimeConfig(exchange=exchange)

    @property
    def node_id(self) -> str:
        return self._node_id
```

### 5.3 Cache.__init__ 改造

```python
# ztrade/infra/cache.py — 构造函数签名变更

class Cache:
    def __init__(self, node_id: str, redis_client: Any | None = None) -> None:
        self._node_id = node_id          # 原: self._exchange = exchange
        self._redis = redis_client
        # ...其余不变...

    # 所有内部调用 CacheKey.xxx(self._exchange, ...) 改为 CacheKey.xxx(self._node_id, ...)
    # 示例:
    def update_account(self, account: dict[str, Any]) -> None:
        self._account = account
        self._sync_to_redis(CacheKey.account(self._node_id), account)
        #                                    ^^^^^^^^^^^^^^ 原: self._exchange
```

### 5.4 CommandHandler 改造

```python
# ztrade/infra/command_handler.py — 关键变更

from ztrade.core.enums import CommandType

class CommandHandler:
    def __init__(self, node_id: str, redis_client: Optional[Any] = None) -> None:
        self._node_id = node_id                              # 原: self._exchange
        self._redis = redis_client
        self._key = CacheKey.cmd(node_id)                    # 原: _CMD_KEY_TEMPLATE.format(exchange=exchange)
        self._reply_key = CacheKey.cmd_reply(node_id)        # 原: _REPLY_KEY_TEMPLATE.format(exchange=exchange)
        self._handlers: dict[str, list[Callable]] = {}
```

### 5.5 RuntimeConfig 改造 + 迁移逻辑

```python
# ztrade/infra/runtime_config.py — 关键变更

class RuntimeConfig:
    def __init__(self, redis_client: Any = None, node_id: str = "default_paper") -> None:
        self._lock = threading.RLock()
        self._store: dict[str, Any] = dict(DEFAULTS)
        self._redis = redis_client
        self._node_id = node_id
        self._redis_key = CacheKey.config_risk(node_id)     # 新 key: config:{node_id}:risk

        if self._redis is not None:
            self._migrate_and_load()

    def _migrate_and_load(self) -> None:
        """加载配置。如果存在旧 key，执行一次性迁移。"""
        # 1) 新 key 已存在 → 直接加载
        if self._redis.exists(self._redis_key):
            self._load_from_redis()
            return

        # 2) 检查旧 key（兼容迁移）
        exchange = self._node_id.rsplit("_", 1)[0]  # binance_live → binance
        old_key = f"ztrade:runtime_config:{exchange}"

        if self._redis.exists(old_key):
            old_data = self._redis.hgetall(old_key)
            if old_data:
                logger.info(
                    "Migrating RuntimeConfig: %s → %s (%d params)",
                    old_key, self._redis_key, len(old_data),
                )
                self._redis.hmset(self._redis_key, old_data)
                self._redis.delete(old_key)
                self._load_from_redis()
                return

        # 3) 全新启动 → 写入默认值
        self._redis.hmset(self._redis_key, {k: str(v) for k, v in DEFAULTS.items()})
        logger.info("RuntimeConfig: initialized with defaults at %s", self._redis_key)
```

### 5.6 deps.py 改造

```python
# ztrade/webapi/deps.py — node_id 注册

_node_registry: dict[str, Any] = {}   # key 从 exchange 改为 node_id

def register_node(node_id: str, node: Any) -> None:
    """注册节点。key = node_id，如 'binance_live'"""
    _node_registry[node_id] = node

def unregister_node(node_id: str) -> None:
    _node_registry.pop(node_id, None)

def get_node_or_404(exchange: str, mode: str = "live") -> Any:
    """通过 exchange + mode 查找节点。WebAPI 路由调用此方法。"""
    from ztrade.core.node_id import make_node_id
    node_id = make_node_id(exchange, mode)
    node = _node_registry.get(node_id)
    if node is None:
        raise HTTPException(status_code=404, detail=f"Node '{node_id}' not found")
    return node
```

### 5.7 StateManager 改造

```python
# ztrade/infra/state_manager.py — 参数从 exchange → node_id

class RedisStateManager:
    def sync_position(self, node_id: str, position: Any) -> None:
        key = CacheKey.position(node_id, position.strategy_id, position.instrument_id)
        # ...

    def sync_account(self, node_id: str, account: Any) -> None:
        key = CacheKey.account(node_id)
        # ...

    def sync_order(self, node_id: str, order: Any) -> None:
        key = CacheKey.order(node_id, order.client_order_id)
        # ...

    def sync_protection(self, node_id: str, position_id: str, data: dict) -> None:
        key = CacheKey.bracket(node_id, position_id)
        # ...

    def publish_alert(self, node_id: str, alert_data: dict) -> None:
        channel = CacheKey.pub_alert(node_id)
        self._redis.publish(channel, json.dumps(alert_data))
```

---

## 6. 改动文件清单与步骤

### 步骤 1: 新建文件（无风险）
| 文件 | 操作 | 说明 |
|------|------|------|
| `ztrade/core/enums.py` | **新建** | 统一枚举入口 + 新增 12 个枚举 |
| `ztrade/core/constants.py` | **新建** | 全局常量 |
| `ztrade/core/node_id.py` | **新建** | node_id 生成/解析 |

### 步骤 2: 修改 CacheKey 类（核心改动）
| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/infra/cache.py` | **修改** | CacheKey: exchange→node_id, 增加 state/bracket/cmd/config 方法; Cache.__init__: exchange→node_id |

### 步骤 3: 修改基础设施类
| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/infra/command_handler.py` | **修改** | __init__ 参数 exchange→node_id, 使用 CacheKey |
| `ztrade/infra/runtime_config.py` | **修改** | __init__ 参数+key格式+迁移逻辑 |
| `ztrade/infra/state_manager.py` | **修改** | 所有方法参数 exchange→node_id |

### 步骤 4: 修改 TradingNode
| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/trading_node/node.py` | **修改** | __init__ 新增 self._node_id, 所有子组件初始化传 node_id |

### 步骤 5: 修改 WebAPI 注册
| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/webapi/deps.py` | **修改** | registry key 从 exchange→node_id, get_node_or_404 接受 mode 参数 |

### 验证清单
- [ ] `make_node_id("binance", "live")` → `"binance_live"`
- [ ] `parse_node_id("binance_live")` → `("binance", TradingMode.LIVE)`
- [ ] `CacheKey.account("binance_live")` → `"state:binance_live:account"`
- [ ] `CacheKey.position("binance_live", "macro_btc", "BTCUSDT")` → `"state:binance_live:position:macro_btc:BTCUSDT"`
- [ ] `CacheKey.config_risk("binance_live")` → `"config:binance_live:risk"`
- [ ] RuntimeConfig 启动检测旧 key `ztrade:runtime_config:binance` 并迁移
- [ ] TradingNode(exchange="binance", mode="live").node_id == "binance_live"
- [ ] `deps.get_node_or_404("binance", mode="live")` 能找到已注册节点
- [ ] 所有 Redis key 前缀为 `state:binance_live:` 而非 `state:binance:`

---

## 7. 与后续模块的接口约定

| 后续模块 | 从 M01 获取 | 使用方式 |
|---------|------------|---------|
| M02 DataEngine | `CacheKey.candle()`, `Interval` 枚举 | 写入 K线到 Redis |
| M03 SignalEngine | `SignalType`, `RiskRule.R0` | 信号生成 + R0 预检 |
| M04 RiskEngine | `EngineState`, `RiskRule`, `CloseReason`, `CacheKey.config_risk()` | 风控判断 + 状态管理 |
| M05 ExecutionEngine | `CommandType`, `OrderStatus`, `CacheKey.order()` | 订单执行 + Redis 同步 |
| M06 ProtectionEngine | `BracketStatus`, `CacheKey.bracket()` | TP/SL 保护 + Redis 同步 |
| M07 DecisionStore | `IntentStatus`, `CloseReason`, `AlertType`, `AlertSeverity` | 三表 + alert_history 持久化 |
| M08 CommandHandler | `CommandType`, `CacheKey.cmd()` | 命令接收与分发 |
| M09 WebAPI | `CacheKey.*`, `parse_node_id()`, 所有枚举 | HTTP/WS 接口 |
| M10 前端 | 枚举值作为 API 响应的字面量 | 前端 TypeScript enum 对齐 |
