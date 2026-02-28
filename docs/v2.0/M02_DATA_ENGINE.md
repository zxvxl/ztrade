# 模块 ② DataEngine — 可执行技术方案

**模块编号**: M02
**依赖**: M01（CacheKey, Enums, Constants, node_id）
**被依赖**: M03 SignalEngine, M04 RiskEngine, M06 ProtectionEngine, M09 WebAPI
**预估工时**: 4-6h
**涉及文件**: 3 个修改 + 1 个新增

---

## 1. 模块在系统中的位置

```
┌──────────────────────────────────────────────────────────────────┐
│                        TradingNode                               │
│                                                                  │
│   ┌──────────────────┐    ┌──────────────┐   ┌───────────────┐  │
│   │ MarketData       │    │  SignalEngine │   │ RiskEngine    │  │
│   │ Adapter (Binance/│───▶│  (M03)       │──▶│ (M04)         │  │
│   │ OKX)             │    └──────────────┘   └───────────────┘  │
│   └────────┬─────────┘                                          │
│            │ on_raw_candle(CandleEvent)                          │
│            ▼                                                     │
│   ┌════════════════════════════════════════════════════════════┐ │
│   ║              M02 DataEngine                                ║ │
│   ║  ┌───────────────┐  ┌──────────────┐  ┌────────────────┐  ║ │
│   ║  │ Candle Store   │  │ Aggregator   │  │ Freshness      │  ║ │
│   ║  │ (L1 + L2)     │  │ (1m→5m→1h)  │  │ Monitor        │  ║ │
│   ║  └───────┬───────┘  └──────────────┘  └────────────────┘  ║ │
│   ║          │                                                 ║ │
│   ║          ▼                                                 ║ │
│   ║  ┌───────────────────────────────────────────────────┐     ║ │
│   ║  │ MessageBus: events.candle.{instrument_id}.{itv}   │     ║ │
│   ║  └───────────────────────────────────────────────────┘     ║ │
│   ╚════════════════════════════════════════════════════════════╝ │
│            │                            │                        │
│            ▼                            ▼                        │
│   ┌────────────────┐           ┌────────────────┐               │
│   │ Cache (L1 mem) │           │ Redis (L2)     │               │
│   │ deque≤500 bars │           │ state:{nid}:   │               │
│   └────────────────┘           │ candle:{s}:{i} │               │
│                                └────────────────┘               │
│                                        │                        │
│                                        ▼                        │
│                             ┌──────────────────┐                │
│                             │ WebSocket 2s snap│                │
│                             │ (M09 WebAPI)     │                │
│                             └──────────────────┘                │
└──────────────────────────────────────────────────────────────────┘
```

**职责边界**:
- 接收市场数据适配器推送的 CandleEvent（任意时间周期）
- 存储已完成K线到 Cache（L1 内存 + L2 Redis）
- 低周期→高周期聚合（1m → 5m / 15m / 1h），基于时间戳对齐
- 将 `ts_close` 写入 Redis candle HASH，供数据新鲜度检测
- 通过 MessageBus 发布 CandleEvent 给下游订阅者（SignalEngine 等）

**不负责**:
- WebSocket 连接管理（由 MarketData Adapter 负责）
- 信号生成（由 SignalEngine 订阅 MessageBus 消费）
- Redis 连接管理（由 TradingNode 注入）
- K线历史数据加载（由 HistoricalDataSource / download_data.py 负责）

---

## 2. 业务流程

### 2.1 K线数据流（Live/Paper 模式）

```
BinanceMarketDataAdapter
  │  WebSocket kline 消息 (JSON)
  │  过滤 x=True (已收盘K线)
  ▼
_dispatch_candle()
  │  构建 CandleEvent(instrument_id, interval="1m", OHLCV, ts_open, ts_close, is_closed=True)
  ▼
DataEngine.on_raw_candle(event)
  │
  ├─ is_closed == False → 忽略（不存储未完成K线）
  │
  ├─ 存储原始K线
  │   ├─ Cache.add_candle(instrument_id, "1m", event)  → L1 deque (≤500)
  │   └─ _sync_candle_to_redis(event)                  → L2 Redis HASH
  │
  ├─ MessageBus.publish("events.candle.BTCUSDT.1m", event)
  │
  └─ 聚合到高周期
      ├─ _aggregate(event, "5m")   → 每 5 根 1m → 1 根 5m
      ├─ _aggregate(event, "15m")  → 每 15 根 1m → 1 根 15m
      └─ _aggregate(event, "1h")   → 每 60 根 1m → 1 根 1h
          │
          └─ 聚合K线完成时:
              ├─ Cache.add_candle(...)
              ├─ _sync_candle_to_redis(agg_event)
              └─ MessageBus.publish("events.candle.BTCUSDT.1h", agg_event)
```

### 2.2 数据新鲜度检测（I-04）

```
DataEngine._sync_candle_to_redis(event)
  │
  ├─ key = CacheKey.candle(node_id, symbol, interval)
  │    → "state:binance_live:candle:BTCUSDT:1m"
  │
  └─ HSET key {
         "open":     "42500.00",
         "high":     "42800.00",
         "low":      "42400.00",
         "close":    "42750.00",
         "volume":   "1234.56",
         "ts_open":  "1740481860000",
         "ts_close": "1740481920000"    ← 数据新鲜度检测依据
     }

WebAPI 新鲜度检测逻辑（M09 实现）:
  now_ms = time.time() * 1000
  ts_close = int(redis.hget(key, "ts_close"))
  stale_threshold_ms = 2 * 60_000  # 2 分钟 (1m K线: 最多落后 1 根)
  is_fresh = (now_ms - ts_close) < stale_threshold_ms
```

### 2.3 Backtest 模式数据流

```
BacktestEngine._replay_candles()
  │  从 Parquet/CSV 读取历史K线
  │  按 ts_open 升序排列
  ▼
DataEngine.on_raw_candle(event)
  │  完全相同的处理逻辑
  │  Cache: redis_client=None → 仅 L1 内存
  │  聚合逻辑不变（1m→5m→1h）
  ▼
MessageBus.publish(...)
  │  BacktestMessageBus: 同步调用
  ▼
SignalEngine.on_candle(event)
```

---

## 3. Redis 数据结构

### 3.1 最新K线 HASH（每品种每周期一个 key）

| Key 模式 | 类型 | TTL | 写入方 | 读取方 |
|----------|------|-----|--------|--------|
| `state:{node_id}:candle:{symbol}:{interval}` | HASH | 无 | DataEngine._sync_candle_to_redis | WebSocket snapshot, GET /market/candles |

**HASH 字段明细**（与 M01 §4.3 保持一致）:

```
state:binance_live:candle:BTCUSDT:1m
{
    "open":     "42500.00",      # string(Decimal)
    "high":     "42800.00",
    "low":      "42400.00",
    "close":    "42750.00",
    "volume":   "1234.56",
    "ts_open":  "1740481860000", # int64 ms
    "ts_close": "1740481920000"  # int64 ms — 数据新鲜度检测依据
}
```

**设计决策**:
- Redis 中仅存储**最新一根**已完成K线（非时序数据库，不存历史）
- 历史K线由 L1 Cache 内存的 `deque(maxlen=500)` 持有
- WebAPI 需要历史K线时，从 Cache L1 读取（同进程）或 DecisionStore 查询
- 每次写入覆盖上一根 — 无需 TTL，无膨胀风险

### 3.2 Redis 写入频率估算

| 品种 × 周期 | 写入频率 | 说明 |
|-------------|---------|------|
| BTCUSDT × 1m | 1次/分钟 | 每根1m K线收盘 |
| BTCUSDT × 5m | 1次/5分钟 | 聚合完成 |
| BTCUSDT × 15m | 1次/15分钟 | 聚合完成 |
| BTCUSDT × 1h | 1次/小时 | 聚合完成 |

3 品种 × 4 周期 = 12 个 key，每分钟最多 3 次 HSET（1m 周期）。
Redis 写入负载极低，无需批量优化。

---

## 4. 并发处理

### 4.1 写入集中原则

```
┌─────────────────────────────────────────────────────────────┐
│                    写入方（单线程）                           │
│                                                             │
│  BinanceAdapter._on_message() → DataEngine.on_raw_candle() │
│       (daemon thread: binance-md)                           │
│                                                             │
│  注: 每个 Adapter 独占一个 daemon thread                     │
│       DataEngine 方法非线程安全 — 但只有一个调用方            │
└─────────────────────────────────────────────────────────────┘

┌─────────────────────────────────────────────────────────────┐
│                    读取方（多线程安全）                       │
│                                                             │
│  SignalEngine: bus.subscribe → on_candle()                  │
│  WebAPI:       Cache.get_candles() → 返回 list(deque) 快照  │
│  WebSocket:    Redis HGETALL → 最新K线                      │
│                                                             │
│  Cache.get_candles() 返回 list() 拷贝 — 读取安全            │
│  Redis: 线程安全 (redis-py connection pool)                  │
└─────────────────────────────────────────────────────────────┘
```

**线程安全分析**:
1. **DataEngine 内部状态**（`_agg_buffers`）: 仅由 MarketData Adapter 的 daemon thread 写入。单 Adapter 场景下无并发问题。多 Adapter 场景（v2）需加锁。
2. **Cache._candles**（`dict[str, deque]`）: 写入来自 DataEngine（单线程），读取来自 WebAPI/SignalEngine。`deque.append()` 和 `list(deque)` 在 CPython 下是 GIL-protected 的原子操作。
3. **Redis HSET**: redis-py 使用 connection pool，本身线程安全。

### 4.2 多品种处理

```
symbols = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]

BinanceAdapter 订阅:
  wss://stream.binance.com:9443/stream?streams=btcusdt@kline_1m/ethusdt@kline_1m/solusdt@kline_1m

所有品种共享同一个 WebSocket 连接 + 同一个 daemon thread
  → DataEngine.on_raw_candle() 按品种分别处理
  → 聚合缓冲区按 (instrument_id, interval) 隔离

Redis key 自然按品种隔离:
  state:binance_live:candle:BTCUSDT:1m
  state:binance_live:candle:ETHUSDT:1m
  state:binance_live:candle:SOLUSDT:1m
```

---

## 5. 代码框架

### 5.1 DataEngine 改造（核心变更）

**当前代码**: `ztrade/data/data_engine.py` — 仅写 L1 Cache，不写 Redis

**目标**: 新增 Redis L2 写入 + 数据新鲜度字段

```python
# ztrade/data/data_engine.py — 改造后

from __future__ import annotations

import logging
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Optional

from ztrade.core.events.market import CandleEvent
from ztrade.core.interfaces import IClock, IMessageBus
from ztrade.infra.cache import Cache, CacheKey

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)

AGGREGATION_TARGETS: dict[str, list[str]] = {
    "1m": ["5m", "15m", "1h"],
}

INTERVAL_MS: dict[str, int] = {
    "1m": 60_000,
    "5m": 300_000,
    "15m": 900_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}


def _get_bar_start_ms(timestamp_ms: int, interval: str) -> int:
    if interval not in INTERVAL_MS:
        return timestamp_ms
    interval_ms = INTERVAL_MS[interval]
    return (timestamp_ms // interval_ms) * interval_ms


class DataEngine:
    """K线缓存、聚合与分发。

    改动点 (vs 现有代码):
    1. 构造函数新增 node_id 参数（供 Redis key 生成）
    2. 新增 _sync_candle_to_redis() — 写入最新K线 HASH 到 Redis L2
    3. on_raw_candle() 调用链增加 Redis 同步
    """

    def __init__(
        self,
        clock: IClock,
        bus: IMessageBus,
        cache: Cache,
        node_id: str = "",                       # ← 新增
        redis_client: Any | None = None,         # ← 新增
    ) -> None:
        self._clock = clock
        self._bus = bus
        self._cache = cache
        self._node_id = node_id                  # ← 新增
        self._redis = redis_client               # ← 新增

        # Aggregation buffers: (instrument_id, target_interval) -> partial bar
        self._agg_buffers: dict[tuple[str, str], dict] = {}

    def on_raw_candle(self, event: CandleEvent) -> None:
        """处理传入K线。仅存储已收盘K线。"""
        if not event.is_closed:
            return

        # L1: 存入内存 deque
        self._cache.add_candle(event.instrument_id, event.interval, event)

        # L2: 同步到 Redis（最新一根K线 HASH）
        self._sync_candle_to_redis(event)

        # 发布到 MessageBus
        topic = f"events.candle.{event.instrument_id}.{event.interval}"
        self._bus.publish(topic, event)

        # 聚合到高周期
        targets = AGGREGATION_TARGETS.get(event.interval, [])
        for target_interval in targets:
            self._aggregate(event, target_interval)

    def _sync_candle_to_redis(self, event: CandleEvent) -> None:
        """将最新K线写入 Redis HASH（覆盖式）。

        Key: state:{node_id}:candle:{symbol}:{interval}
        关键字段: ts_close — 数据新鲜度检测依据（I-04）
        """
        if self._redis is None or not self._node_id:
            return
        key = CacheKey.candle(self._node_id, event.instrument_id, event.interval)
        try:
            self._redis.hset(key, mapping={
                "open": str(event.open),
                "high": str(event.high),
                "low": str(event.low),
                "close": str(event.close),
                "volume": str(event.volume),
                "ts_open": str(event.ts_open),
                "ts_close": str(event.ts_close),    # ← I-04: 数据新鲜度
            })
        except Exception:
            logger.warning(
                "Failed to sync candle %s:%s to Redis",
                event.instrument_id, event.interval,
                exc_info=True,
            )

    def _aggregate(self, event: CandleEvent, target_interval: str) -> None:
        """聚合 1m K线到高周期。基于时间戳边界对齐。

        不变: 与现有实现逻辑完全相同，新增 Redis 同步。
        """
        key = (event.instrument_id, target_interval)
        interval_ms = INTERVAL_MS.get(target_interval)
        if interval_ms is None:
            return

        bar_start_ms = _get_bar_start_ms(event.ts_open, target_interval)

        buffer = self._agg_buffers.get(key)
        if buffer is None or buffer["ts_open"] != bar_start_ms:
            buffer = {
                "open": event.open,
                "high": event.high,
                "low": event.low,
                "close": event.close,
                "volume": event.volume,
                "ts_open": bar_start_ms,
                "ts_close": bar_start_ms + interval_ms,
                "count": 1,
            }
            self._agg_buffers[key] = buffer
        else:
            buffer["high"] = max(buffer["high"], event.high)
            buffer["low"] = min(buffer["low"], event.low)
            buffer["close"] = event.close
            buffer["volume"] += event.volume
            buffer["count"] += 1

        if event.ts_close >= buffer["ts_close"]:
            agg_event = CandleEvent(
                instrument_id=event.instrument_id,
                interval=target_interval,
                open=buffer["open"],
                high=buffer["high"],
                low=buffer["low"],
                close=buffer["close"],
                volume=buffer["volume"],
                ts_open=buffer["ts_open"],
                ts_close=buffer["ts_close"],
                is_closed=True,
            )
            # L1
            self._cache.add_candle(event.instrument_id, target_interval, agg_event)
            # L2: Redis 同步
            self._sync_candle_to_redis(agg_event)
            # 发布
            topic = f"events.candle.{event.instrument_id}.{target_interval}"
            self._bus.publish(topic, agg_event)
            logger.debug(
                "Aggregated %s candle for %s ts=%d (from %d 1m bars)",
                target_interval, event.instrument_id,
                buffer["ts_open"], buffer["count"],
            )
            del self._agg_buffers[key]

    def get_latest_candle_ts(self, instrument_id: str, interval: str = "1m") -> int | None:
        """返回指定品种最新K线的 ts_close（从 L1 读取）。

        用途: 本地数据新鲜度快速检查（无需查 Redis）。
        """
        candles = self._cache.get_candles(instrument_id, interval, n=1)
        if not candles:
            return None
        latest = candles[-1]
        return getattr(latest, "ts_close", None)
```

### 5.2 TradingNode._stage4_init_engines 改造

```python
# ztrade/trading_node/node.py — _stage4_init_engines 中 DataEngine 初始化

# 当前代码:
#   self._data_engine = DataEngine(clock=self._clock, bus=self._bus, cache=self._cache)

# 改为 (I-01 + I-04):
self._data_engine = DataEngine(
    clock=self._clock,
    bus=self._bus,
    cache=self._cache,
    node_id=self._node_id,           # ← 新增: M01 node_id
    redis_client=self._redis,        # ← 新增: Redis L2 写入
)
```

### 5.3 WebSocket 快照中的K线数据（M09 使用）

WebSocket 2s snapshot 需要包含最新K线信息，供前端展示实时行情：

```python
# ztrade/webapi/routes/ws.py — _build_snapshot() 中追加 candles 字段

def _build_candle_snapshot(cache, symbols: list[str]) -> list[dict]:
    """从 L1 Cache 获取各品种最新 1m K线。"""
    result = []
    for symbol in symbols:
        candles = cache.get_candles(symbol, "1m", n=1)
        if candles:
            c = candles[-1]
            result.append({
                "instrument_id": symbol,
                "interval": "1m",
                "open": str(c.open),
                "high": str(c.high),
                "low": str(c.low),
                "close": str(c.close),
                "volume": str(c.volume),
                "ts_close": c.ts_close,
            })
    return result

# snapshot["data"]["candles"] = _build_candle_snapshot(cache, symbols)
```

**前端 WebSocket 消息格式**:
```json
{
    "type": "snapshot",
    "ts": 1740481920000,
    "data": {
        "nodes": [...],
        "positions": [...],
        "portfolio": {...},
        "candles": [
            {
                "instrument_id": "BTCUSDT",
                "interval": "1m",
                "open": "42500.00",
                "high": "42800.00",
                "low": "42400.00",
                "close": "42750.00",
                "volume": "1234.56",
                "ts_close": 1740481920000
            }
        ]
    }
}
```

---

## 6. 异常处理

### 6.1 行情延迟 / 数据中断

```
场景: Binance WebSocket 断开 / K线延迟超过阈值

检测方式:
  DataEngine 不主动检测 — 由 ConnectionManager 监控连接状态。
  WebAPI 读取 Redis ts_close 判断新鲜度 (§2.2)。

处理链路:
  BinanceAdapter._on_close()
    → self._on_degraded("Binance WS error: ...")
    → ConnectionManager.on_market_ws_disconnected()
    → TradingNode._on_degraded(reason)
    → TradingNode._transition(NodeState.DEGRADED)
    → AlertEvent 发布 (events.system.alert)
    → SignalEngine 仍收不到 CandleEvent → 不会产生新信号 (fail-safe)
```

### 6.2 Redis 写入失败

```
场景: Redis 不可用 / 网络瞬断

处理:
  _sync_candle_to_redis() 内部 try/except
    → 仅打 WARNING 日志，不中断 DataEngine 核心逻辑
    → L1 Cache 仍正常工作
    → WebSocket snapshot 从 L1 Cache 读取（同进程），不受 Redis 故障影响
    → Redis 恢复后，下一根K线自动覆盖写入（最终一致）
```

### 6.3 聚合数据间隙

```
场景: 1m K线缺失（如 10:03 缺失，10:01 → 10:02 → 10:04）

处理:
  时间戳对齐算法确保 5m 聚合不会跨越边界:
    bar_start_ms = (ts_open // 300_000) * 300_000
  缺失的 1m bar 不影响聚合逻辑 — 5m bar 的 count 字段会 < 5
  当 ts_close >= buffer["ts_close"] 时仍正常触发聚合完成

  不做"补数据"(backfill) — v1 不需要
  WebAPI 可通过 count 字段向前端提示数据完整性
```

---

## 7. 数据源接口

### 7.1 现有适配器

| 适配器 | 文件 | 数据源 | 品种 |
|--------|------|--------|------|
| BinanceMarketDataAdapter | `ztrade/data/adapters/binance_md.py` | Binance Combined Stream | 多品种 |
| OKXMarketDataAdapter | `ztrade/data/adapters/okx_md.py` | OKX WS v5 | 多品种 |

### 7.2 适配器 → DataEngine 接口

所有适配器统一调用 `DataEngine.on_raw_candle(CandleEvent)`:

```python
# 接口约定 (已实现):
class CandleEvent:
    instrument_id: str      # "BTCUSDT" (大写)
    interval: str           # "1m"
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    ts_open: int            # Bar 开始时间 (epoch ms)
    ts_close: int           # Bar 结束时间 (epoch ms)
    is_closed: bool         # True = 已收盘

# 约束:
# - is_closed=False 的 event 会被 DataEngine 忽略
# - interval 必须是 INTERVAL_MS 中定义的值
# - ts_open / ts_close 必须是毫秒级 epoch 时间戳
# - OHLCV 使用 Decimal 精度 (不用 float)
```

### 7.3 新增适配器指南

新交易所适配器只需实现:
1. WebSocket 连接和重连逻辑
2. 消息解析 → 构建 CandleEvent
3. 调用 `data_engine.on_raw_candle(event)`
4. 在 `ztrade/adapters/registry.py` 中注册

---

## 8. 事件系统

### 8.1 DataEngine 发布的事件

| Topic 模式 | 事件类型 | 触发时机 | 订阅方 |
|-----------|---------|---------|--------|
| `events.candle.{instrument_id}.{interval}` | CandleEvent | 每根K线收盘（原始 + 聚合） | SignalEngine |

### 8.2 事件消费关系

```
DataEngine
  │  publish("events.candle.BTCUSDT.1m", event)
  │  publish("events.candle.BTCUSDT.5m", event)   (聚合)
  │  publish("events.candle.BTCUSDT.1h", event)   (聚合)
  │
  ├──▶ SignalEngine
  │     subscribe("events.candle.BTCUSDT.1m")
  │     → 策略收到K线 → 计算指标 → 生成 SignalEvent
  │
  └──▶ (v2) AIObserver
        subscribe("events.candle.*.1h")
        → 小时级别市场分析
```

### 8.3 与 MessageBus 的兼容

DataEngine 使用 topic 通配模式发布，MessageBus 支持:
- 精确匹配: `events.candle.BTCUSDT.1m`
- 通配匹配: `events.candle.BTCUSDT.*`（所有周期）
- 通配匹配: `events.candle.*.*`（所有品种所有周期）

---

## 9. 性能指标

| 指标 | 目标 | 说明 |
|------|------|------|
| on_raw_candle 延迟 | < 1ms (p99) | L1 写入 + MessageBus publish |
| Redis HSET 延迟 | < 5ms (p99) | 单 key 覆盖写入，非阻塞（WARNING 降级） |
| 内存占用 (3品种) | < 15MB | 3 × 4周期 × 500根 × ~200B = ~1.2MB 实际值 |
| 聚合精度 | 0 误差 | Decimal 运算，无浮点漂移 |

---

## 10. 改动文件清单与步骤

### 步骤 1: 修改 DataEngine（核心改动）

| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/data/data_engine.py` | **修改** | 构造函数新增 node_id + redis_client; 新增 _sync_candle_to_redis(); get_latest_candle_ts() |

**具体改动**:
1. `__init__` 新增 `node_id: str = ""` 和 `redis_client: Any | None = None` 参数
2. 新增 `_sync_candle_to_redis(self, event: CandleEvent)` 方法
3. `on_raw_candle()` 中调用 `_sync_candle_to_redis(event)`
4. `_aggregate()` 中聚合完成时调用 `_sync_candle_to_redis(agg_event)`
5. 新增 `get_latest_candle_ts()` 辅助方法
6. 顶部新增 `from ztrade.infra.cache import CacheKey` import

### 步骤 2: 修改 TradingNode 初始化

| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/trading_node/node.py` | **修改** | _stage4_init_engines 中 DataEngine 构造参数 |

**具体改动** (1 行):
```python
# 原:
self._data_engine = DataEngine(clock=self._clock, bus=self._bus, cache=self._cache)
# 改为:
self._data_engine = DataEngine(
    clock=self._clock, bus=self._bus, cache=self._cache,
    node_id=self._node_id, redis_client=self._redis,
)
```

> 注: 依赖 M01 的 `self._node_id` 字段。若 M01 尚未实施，可暂用 `self._exchange` 作为 fallback。

### 步骤 3: 修改 WebSocket snapshot（可选，M09 实施）

| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/webapi/routes/ws.py` | **修改** | _build_snapshot() 追加 candles 字段 |

### 步骤 4: 新增单元测试

| 文件 | 操作 | 说明 |
|------|------|------|
| `tests/unit/test_data_engine.py` | **新建** | DataEngine Redis 同步 + 聚合 + 新鲜度测试 |

---

## 11. 单元测试框架

```python
# tests/unit/test_data_engine.py

"""DataEngine 单元测试 — 覆盖 M02 所有改动点。"""

import pytest
from decimal import Decimal
from unittest.mock import MagicMock, patch
from ztrade.core.events.market import CandleEvent
from ztrade.data.data_engine import DataEngine


@pytest.fixture
def mock_deps():
    """构建 DataEngine 依赖的 mock 对象。"""
    clock = MagicMock()
    clock.timestamp_ms.return_value = 1740481920000
    bus = MagicMock()
    cache = MagicMock()
    redis = MagicMock()
    return clock, bus, cache, redis


def _make_candle(instrument_id="BTCUSDT", interval="1m",
                 ts_open=1740481860000, ts_close=1740481920000) -> CandleEvent:
    return CandleEvent(
        instrument_id=instrument_id,
        interval=interval,
        open=Decimal("42500"),
        high=Decimal("42800"),
        low=Decimal("42400"),
        close=Decimal("42750"),
        volume=Decimal("100"),
        ts_open=ts_open,
        ts_close=ts_close,
        is_closed=True,
    )


class TestRedisSync:
    """测试 Redis L2 写入。"""

    def test_sync_candle_writes_to_redis(self, mock_deps):
        clock, bus, cache, redis = mock_deps
        engine = DataEngine(clock=clock, bus=bus, cache=cache,
                            node_id="binance_live", redis_client=redis)
        candle = _make_candle()
        engine.on_raw_candle(candle)

        # 验证 Redis HSET 被调用
        redis.hset.assert_called()
        call_args = redis.hset.call_args
        key = call_args[0][0]
        mapping = call_args[1]["mapping"]
        assert key == "state:binance_live:candle:BTCUSDT:1m"
        assert mapping["ts_close"] == "1740481920000"

    def test_no_redis_no_error(self, mock_deps):
        clock, bus, cache, _ = mock_deps
        engine = DataEngine(clock=clock, bus=bus, cache=cache,
                            node_id="binance_live", redis_client=None)
        candle = _make_candle()
        # 不应抛异常
        engine.on_raw_candle(candle)

    def test_redis_failure_does_not_block(self, mock_deps):
        clock, bus, cache, redis = mock_deps
        redis.hset.side_effect = ConnectionError("Redis down")
        engine = DataEngine(clock=clock, bus=bus, cache=cache,
                            node_id="binance_live", redis_client=redis)
        candle = _make_candle()
        # 不应抛异常，L1 Cache 仍正常
        engine.on_raw_candle(candle)
        cache.add_candle.assert_called_once()


class TestAggregation:
    """测试K线聚合 + Redis 同步。"""

    def test_5m_aggregation_triggers_redis_sync(self, mock_deps):
        clock, bus, cache, redis = mock_deps
        engine = DataEngine(clock=clock, bus=bus, cache=cache,
                            node_id="binance_live", redis_client=redis)

        # 发送 5 根 1m K线 (ts_open 对齐到 5m 边界)
        base_ts = 1740481800000  # 对齐到 5m 边界
        for i in range(5):
            candle = _make_candle(
                ts_open=base_ts + i * 60_000,
                ts_close=base_ts + (i + 1) * 60_000,
            )
            engine.on_raw_candle(candle)

        # 验证: 5 次 1m 写入 + 1 次 5m 聚合写入 = 至少 6 次 hset
        assert redis.hset.call_count >= 6

    def test_unclosed_candle_ignored(self, mock_deps):
        clock, bus, cache, redis = mock_deps
        engine = DataEngine(clock=clock, bus=bus, cache=cache,
                            node_id="binance_live", redis_client=redis)
        candle = CandleEvent(
            instrument_id="BTCUSDT", interval="1m",
            open=Decimal("42500"), high=Decimal("42800"),
            low=Decimal("42400"), close=Decimal("42750"),
            volume=Decimal("100"),
            ts_open=1740481860000, ts_close=1740481920000,
            is_closed=False,
        )
        engine.on_raw_candle(candle)
        cache.add_candle.assert_not_called()
        redis.hset.assert_not_called()


class TestFreshness:
    """测试数据新鲜度检测辅助。"""

    def test_get_latest_candle_ts(self, mock_deps):
        clock, bus, cache, redis = mock_deps
        candle = _make_candle()
        cache.get_candles.return_value = [candle]
        engine = DataEngine(clock=clock, bus=bus, cache=cache,
                            node_id="binance_live", redis_client=redis)
        ts = engine.get_latest_candle_ts("BTCUSDT", "1m")
        assert ts == 1740481920000

    def test_get_latest_candle_ts_empty(self, mock_deps):
        clock, bus, cache, redis = mock_deps
        cache.get_candles.return_value = []
        engine = DataEngine(clock=clock, bus=bus, cache=cache,
                            node_id="binance_live", redis_client=redis)
        ts = engine.get_latest_candle_ts("BTCUSDT", "1m")
        assert ts is None
```

---

## 12. 验证清单

- [ ] `DataEngine(node_id="binance_live", redis_client=redis)` 构造无异常
- [ ] `on_raw_candle(is_closed=True)` → Redis HSET 被调用, key = `state:binance_live:candle:BTCUSDT:1m`
- [ ] Redis HASH 包含 7 个字段: open, high, low, close, volume, ts_open, ts_close
- [ ] `on_raw_candle(is_closed=False)` → 不写入 Cache 和 Redis
- [ ] 5 根 1m K线后 → 5m 聚合完成 → 聚合K线也写入 Redis
- [ ] Redis 不可用时 → WARNING 日志, L1 Cache 正常工作
- [ ] `get_latest_candle_ts("BTCUSDT", "1m")` 返回最新 ts_close
- [ ] TradingNode 初始化 DataEngine 时传入 node_id 和 redis_client
- [ ] Backtest 模式（redis_client=None）→ 不写 Redis, 聚合逻辑不变
- [ ] WebSocket snapshot 包含 candles 字段（M09 验证）

---

## 13. 与后续模块的接口约定

| 后续模块 | 从 M02 获取 | 使用方式 |
|---------|------------|---------|
| M03 SignalEngine | `events.candle.{instrument_id}.{interval}` | 订阅 MessageBus, 收到 CandleEvent 后计算指标 |
| M04 RiskEngine | 无直接依赖 | 通过 Cache.get_candles() 获取历史K线（辅助风控） |
| M06 ProtectionEngine | 无直接依赖 | 通过 Cache.get_candles() 获取当前价格 |
| M09 WebAPI | Redis `state:{nid}:candle:*` + Cache L1 | HTTP: 从 Redis 读取最新K线; WS: 从 L1 Cache 构建 snapshot |
| M07 DecisionStore | CandleSnapshot（间接） | SignalTrace 中记录决策时的市场快照 |
