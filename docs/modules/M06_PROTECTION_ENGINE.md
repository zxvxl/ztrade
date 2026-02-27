# M06: ProtectionEngine -- 可执行技术方案

**模块编号**: M06
**依赖**: M01 (基础设施层), M05 (ExecutionEngine), M04 (RiskEngine - R5 强平事件)
**被依赖**: M07 (DecisionStore/bracket_orders), M09 (WebAPI)
**预估工时**: 3-4h (改造为主，核心逻辑已实现)
**涉及文件**: 3 个修改 + 0 个新建

---

## 1. 模块在系统中的位置

```
ExecutionEngine (M05)               RiskEngine (M04)
  │ OrderFilled → PositionOpened      │ R5 forced EXIT
  │ register_protection()             │ (ProtectionEngine cancels brackets)
  ▼                                   ▼
┌─────────────────────────────────────────────────────┐
│                M06 ProtectionEngine                  │
│                                                      │
│  ┌──────────────────────────────────────────────┐    │
│  │ Protection Registry                           │    │
│  │ position_id → Protection (dataclass)          │    │
│  │ stop_order_index: order_id → position_id      │    │
│  └──────────┬───────────────────────────────────┘    │
│             │                                        │
│  ┌──────────┴──────────────────────────────────┐     │
│  │ Layer 1: Exchange STOP_MARKET Order          │     │
│  │ - submit_stop → exchange via ExecutionEngine │     │
│  │ - OrderAccepted → ACTIVE (confirmed)         │     │
│  │ - OrderFilled → TRIGGERED (stop hit)         │     │
│  │ - timeout/failure → FAILED (escalate)        │     │
│  └──────────┬──────────────────────────────────┘     │
│             │ failure                                │
│             ▼                                        │
│  ┌────────────────────────────────────────────────┐  │
│  │ Layer 2: Local Price Monitoring (Fallback)      │  │
│  │ - _on_candle() checks: price <= SL × tolerance  │  │
│  │ - triggered → MARKET order via ExecutionEngine   │  │
│  │ - CRITICAL alert → AlertPublisher                │  │
│  └────────────────────────────────────────────────┘  │
│                                                      │
│  ┌────────────────────────────────────────────────┐  │
│  │ Redis Sync (bracket:{position_id})              │  │
│  │ - tp_price, sl_price, tp_status, sl_status      │  │
│  │ - distance_to_tp_pct, distance_to_sl_pct        │  │
│  └────────────────────────────────────────────────┘  │
└──────────────────────────────┬───────────────────────┘
                               │
         ┌─────────────────────┼─────────────────────┐
         ▼                     ▼                     ▼
   DecisionStore (M07)   Redis/WebSocket (M09)   AlertPublisher
   bracket_orders 表     bracket HASH              pub:alert
```

**职责边界**:
- 对每个持仓维护一个 Protection 记录（SL 必需，TP 可选）
- 双层保护: 交易所 STOP_MARKET + 本地 K线价格监控
- 管理 SL/TP 订单的完整生命周期（PENDING → ACTIVE → TRIGGERED）
- 持仓关闭时自动清理残余保护订单
- 距离计算: distance_to_tp_pct / distance_to_sl_pct
- Redis bracket HASH 同步（供 WebSocket 2s 快照）
- DecisionStore bracket_orders 表持久化

**不负责**:
- 止损价格计算（由策略 SignalEvent.stop_loss 提供）
- 订单提交的底层执行（由 ExecutionEngine 负责）
- 风控判断（由 RiskEngine 负责）
- 持仓管理（由 Portfolio 负责）

---

## 2. 设计约束

| 约束 | 来源 | 说明 |
|------|------|------|
| 一持仓一止损 | ADR-015 | 每个持仓最多一个活跃止损订单 |
| 双层保护 | ADR-015 §3 | 交易所 STOP_MARKET + 本地价格监控 |
| 交易所确认超时 30s | ADR-015 | 超时后升级为本地监控 |
| 最大重试 3 次 | ADR-015 | 超过后 FAILED + CRITICAL 告警 |
| LONG 本地触发容差 | ADR-015 §3 | price <= stop_price × 1.001 |
| SHORT 本地触发容差 | ADR-015 §3 | price >= stop_price × 0.999 |
| EXIT 信号不设保护 | V1 §1.3 | 平仓不需要保护 |
| R5 强平时撤销 brackets | V1 §1.3 | margin 超限强平不需要保护 |
| 回测与实盘共享代码 | ADR-007 | ProtectionEngine 零分支 |

---

## 3. 现有代码审计

### 3.1 已实现（无需重写）

| 组件 | 文件 | 行数 | 状态 |
|------|------|------|------|
| ProtectionEngine 主体 | `ztrade/risk/protection_engine.py` | 359 行 | 核心逻辑完整 |
| StopStatus 枚举 | `ztrade/risk/protection_engine.py:57-63` | -- | PENDING/ACTIVE/TRIGGERED/FAILED/CANCELED |
| Protection dataclass | `ztrade/risk/protection_engine.py:66-98` | -- | 15 个字段 |
| Layer 1: 交易所提交 | `ztrade/risk/protection_engine.py:254-284` | -- | _submit_stop() |
| Layer 2: 本地监控 | `ztrade/risk/protection_engine.py:316-345` | -- | _check_local_trigger() |
| 超时检测 | `ztrade/risk/protection_engine.py:239-246` | -- | 30s 超时 |
| 升级告警 | `ztrade/risk/protection_engine.py:292-314` | -- | _escalate() |
| 持仓关闭清理 | `ztrade/risk/protection_engine.py:347-358` | -- | _cleanup() |
| BracketOrderStatus | `ztrade/core/decision_trace.py:304-339` | -- | TP/SL 追踪数据类 |
| bracket_orders 表 | `ztrade/infra/decision_store.py:145-160` | -- | SQLite 持久化 |

### 3.2 需要改造的部分

| 项目 | 当前代码 | 目标状态 | 优先级 |
|------|---------|---------|--------|
| node_id 传播 | ProtectionEngine 无 node_id | 新增参数，传播到 Redis sync | P0 |
| Redis bracket HASH 同步 | 无 Redis 写入 | register/update/trigger 时写入 Redis | P0 |
| 距离计算 | BracketOrderStatus.update_distance() 只在数据类 | ProtectionEngine 在每 1m K线计算并更新 Redis | P0 |
| DecisionStore 集成 | 无 bracket_orders 写入 | register/update/trigger 时写入 bracket_orders | P1 |
| take_profit 订单提交 | Protection 有 tp 字段但未提交 | 新增 _submit_take_profit() | P1 |
| tp_status 推断 | Protection 缺少 tp_status_inferred | 从持仓 PnL 和 TP 价格推断 | P2 |
| 部分成交处理 | _on_order_event 只处理 Full fill | 增加 PartialFill 数量调整 | P1 |
| R5 强平撤销 | _cleanup 只在 PositionClosed 触发 | 增加 events.risk_decision 监听 | P1 |

---

## 4. 止损保护状态机

```
                 register_protection()
                       │
                       ▼
               ┌───────────┐
               │  PENDING   │ ← _submit_stop() 发送到交易所
               └─────┬─────┘
                     │
        ┌────────────┼────────────────┐
        │            │                │
   OrderAccepted  timeout/         OrderRejected
   (确认)         failure          (拒绝)
        │            │                │
        ▼            │                │
   ┌─────────┐      │         retry_count++
   │  ACTIVE  │      │         retry < 3?
   └────┬────┘      │         ├─ YES: _submit_stop()
        │            │         │       └─→ PENDING
        │            │         └─ NO: _escalate()
        │            ▼                  │
        │     ┌──────────┐             │
        │     │  FAILED   │◄───────────┘
        │     └─────┬────┘
        │           │ local_monitoring = True
   OrderFilled      │ _check_local_trigger()
   (止损触发)       │ price <= SL × tolerance?
        │           │
        ▼           ▼
   ┌──────────────────┐
   │    TRIGGERED      │  (终态: 保护已触发)
   └──────────────────┘

   PositionClosed 事件
        │
        ▼
   ┌──────────────────┐
   │    CANCELED       │  (终态: 持仓已关闭，取消残余订单)
   └──────────────────┘
```

### 4.1 状态转换规则

| 从 | 到 | 触发条件 |
|----|-----|---------|
| (初始) | PENDING | register_protection() 调用 |
| PENDING | ACTIVE | OrderAccepted (交易所确认) |
| PENDING | FAILED | timeout 30s 或 retry >= 3 |
| PENDING | PENDING | OrderRejected + retry < 3 (重试) |
| ACTIVE | TRIGGERED | OrderFilled (止损触发) |
| FAILED | TRIGGERED | _check_local_trigger() (本地监控触发) |
| PENDING/ACTIVE | CANCELED | PositionClosed / _cleanup() |
| * | CANCELED | 手动平仓 / R5 强平 |

---

## 5. 双层保护详解

### 5.1 Layer 1: 交易所 STOP_MARKET 订单

```python
def _submit_stop(self, prot: Protection) -> None:
    """提交 STOP_MARKET 订单到交易所。"""
    side = "SELL" if prot.direction == "LONG" else "BUY"
    coid = f"STOP-{uuid.uuid4().hex[:10]}"
    try:
        actual_coid = self._exec.submit_stop_order(
            instrument_id=prot.instrument_id,
            strategy_id=prot.strategy_id,
            side=side,
            quantity=prot.quantity,
            stop_price=prot.stop_price,
            client_order_id=coid,
        )
        prot.stop_order_id = actual_coid
        self._stop_order_index[actual_coid] = prot.position_id
    except Exception:
        prot.retry_count += 1
        if prot.retry_count >= _MAX_RETRIES:  # 3
            self._escalate(prot)
```

**关键行为**:
- STOP_MARKET 是条件触发订单: 价格到达 stop_price 时，交易所自动以市价平仓
- 无需本系统持续监控（交易所服务端执行）
- 延迟极低（交易所撮合引擎直接处理）

### 5.2 Layer 2: 本地价格监控

```python
def _check_local_trigger(self, prot: Protection, last_price: Decimal) -> None:
    """本地监控: 在每个 1m K线收盘时检查。"""
    triggered = False
    if prot.direction == "LONG":
        # LONG 止损: 价格下跌到 SL 附近
        triggered = last_price <= prot.stop_price * Decimal("1.001")
    else:
        # SHORT 止损: 价格上涨到 SL 附近
        triggered = last_price >= prot.stop_price * Decimal("0.999")

    if triggered:
        # 发送 MARKET 市价单平仓
        self._exec.submit_stop_order(
            instrument_id=prot.instrument_id,
            strategy_id=prot.strategy_id,
            side="SELL" if prot.direction == "LONG" else "BUY",
            quantity=prot.quantity,
            stop_price=last_price,  # 市价
        )
        prot.stop_status = StopStatus.TRIGGERED
        prot.local_monitoring = False
```

**触发条件**:
- `local_monitoring = True` (仅在 FAILED 状态或显式启用时)
- LONG: `close_price <= stop_price × 1.001` (0.1% 容差)
- SHORT: `close_price >= stop_price × 0.999` (0.1% 容差)

**为什么需要本地监控**:
1. 交易所 STOP_MARKET 可能下单失败（余额不足、API 限流等）
2. 网络问题导致订单未到达交易所
3. 交易所维护期间无法下单

### 5.3 升级机制

```
  _submit_stop() 失败
       │
       ├─ retry_count < 3? → 重试 _submit_stop()
       │
       └─ retry_count >= 3? → _escalate()
                                  │
                                  ├─ stop_status = FAILED
                                  ├─ local_monitoring = True
                                  ├─ 发布 CRITICAL 告警 → AlertPublisher
                                  │   "Stop loss FAILED for position {id}
                                  │    ({instrument} {direction} @{price});
                                  │    local monitoring activated"
                                  └─ 每 1m K线执行 _check_local_trigger()
```

---

## 6. Redis bracket HASH 同步 (改造)

### 6.1 Redis Key 结构

```
state:{node_id}:bracket:{position_id}
  HASH:
    tp_price:                "45000.00"
    tp_order_id:             "tp_123"
    tp_status:               "ACTIVE"     # BracketStatus 枚举值
    sl_price:                "40000.00"
    sl_order_id:             "sl_456"
    sl_status:               "ACTIVE"
    current_distance_tp_pct: "5.15"       # 距离 TP 的百分比
    current_distance_sl_pct: "6.54"       # 距离 SL 的百分比
```

### 6.2 写入时机

| 事件 | 写入内容 | 方法 |
|------|---------|------|
| register_protection() | 全量写入 (price, order_id, status="PENDING") | _sync_bracket_to_redis() |
| OrderAccepted (SL) | sl_status = "ACTIVE" | _sync_bracket_to_redis() |
| OrderFilled (SL) | sl_status = "TRIGGERED" | _sync_bracket_to_redis() |
| _escalate() | sl_status = "FAILED" | _sync_bracket_to_redis() |
| update_stop_price() | sl_price, sl_status = "PENDING" | _sync_bracket_to_redis() |
| _on_candle() | distance_to_tp_pct, distance_to_sl_pct | _sync_distances_to_redis() |
| _cleanup() | DEL key | _delete_bracket_from_redis() |

### 6.3 实现

```python
class ProtectionEngine:
    def __init__(self, clock, bus, cache, execution_engine,
                 node_id: str = "unknown",          # NEW
                 redis_state_manager=None,           # NEW
                 decision_store=None):               # NEW
        ...
        self._node_id = node_id
        self._redis_mgr = redis_state_manager
        self._store = decision_store

    def _sync_bracket_to_redis(self, prot: Protection) -> None:
        """同步 bracket 状态到 Redis HASH。"""
        if self._redis_mgr is None:
            return
        data = {
            "sl_price": str(prot.stop_price),
            "sl_order_id": prot.stop_order_id or "",
            "sl_status": prot.stop_status.value,
            "tp_price": str(prot.take_profit_price) if prot.take_profit_price else "",
            "tp_order_id": prot.take_profit_order_id or "",
            "tp_status": "N/A",  # v1: TP 状态推断
        }
        self._redis_mgr.sync_protection(self._node_id, prot.position_id, data)

    def _sync_distances_to_redis(self, prot: Protection, current_price: Decimal) -> None:
        """更新距离百分比到 Redis。"""
        if self._redis_mgr is None or current_price <= 0:
            return

        data = {}
        if prot.stop_price and prot.stop_price > 0:
            if prot.direction == "LONG":
                data["current_distance_sl_pct"] = str(
                    float((current_price - prot.stop_price) / current_price * 100)
                )
            else:
                data["current_distance_sl_pct"] = str(
                    float((prot.stop_price - current_price) / current_price * 100)
                )

        if prot.take_profit_price and prot.take_profit_price > 0:
            if prot.direction == "LONG":
                data["current_distance_tp_pct"] = str(
                    float((prot.take_profit_price - current_price) / current_price * 100)
                )
            else:
                data["current_distance_tp_pct"] = str(
                    float((current_price - prot.take_profit_price) / current_price * 100)
                )

        if data:
            self._redis_mgr.sync_protection(self._node_id, prot.position_id, data)

    def _delete_bracket_from_redis(self, position_id: str) -> None:
        """删除 bracket Redis key。"""
        if self._redis_mgr is None:
            return
        # DEL state:{node_id}:bracket:{position_id}
        self._redis_mgr.delete_bracket(self._node_id, position_id)
```

---

## 7. 距离计算

### 7.1 公式

```
LONG 持仓:
  distance_to_sl_pct = (current_price - sl_price) / current_price × 100
  distance_to_tp_pct = (tp_price - current_price) / current_price × 100

  正值 = 安全距离, 负值 = 已穿越

SHORT 持仓:
  distance_to_sl_pct = (sl_price - current_price) / current_price × 100
  distance_to_tp_pct = (current_price - tp_price) / current_price × 100

示例 (LONG BTCUSDT):
  entry = 42000, current = 41500, sl = 40000, tp = 45000

  distance_to_sl = (41500 - 40000) / 41500 × 100 = 3.61%
  distance_to_tp = (45000 - 41500) / 41500 × 100 = 8.43%
```

### 7.2 更新频率

- 每 1m 闭合 K线更新一次 (`_on_candle()` 中)
- WebSocket 2s 快照读取 Redis 中的值
- 前端展示精度: 2 位小数

### 7.3 改造: _on_candle 增加距离更新

```python
def _on_candle(self, event: CandleEvent) -> None:
    if not event.is_closed:
        return

    for prot in list(self._protections.values()):
        if prot.instrument_id != event.instrument_id:
            continue
        if prot.stop_status in (StopStatus.TRIGGERED, StopStatus.CANCELED):
            continue

        # 1. 检查交易所确认超时 (现有逻辑)
        ...

        # 2. 本地监控触发 (现有逻辑)
        if prot.local_monitoring or prot.stop_status == StopStatus.FAILED:
            self._check_local_trigger(prot, event.close)

        # 3. NEW: 更新距离百分比到 Redis
        self._sync_distances_to_redis(prot, event.close)
```

---

## 8. DecisionStore bracket_orders 写入

### 8.1 表结构 (已实现)

```sql
CREATE TABLE IF NOT EXISTS bracket_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    parent_order_id TEXT UNIQUE NOT NULL,
    tp_order_id TEXT,
    sl_order_id TEXT,
    tp_price TEXT,
    sl_price TEXT,
    tp_status TEXT,
    sl_status TEXT,
    triggered_order TEXT,        -- 'TP' | 'SL' | NULL
    trigger_snapshot TEXT,        -- JSON: BracketTriggerSnapshot
    current_distance_tp_pct REAL,
    current_distance_sl_pct REAL,
    updated_at_ms INTEGER
);
```

### 8.2 写入时机

```python
def _sync_bracket_to_store(self, prot: Protection) -> None:
    """同步 bracket 状态到 DecisionStore。"""
    if self._store is None:
        return

    from ztrade.core.decision_trace import BracketOrderStatus
    status = BracketOrderStatus(
        parent_order_id=prot.stop_order_id or prot.position_id,
        tp_order_id=prot.take_profit_order_id,
        sl_order_id=prot.stop_order_id,
        tp_price=prot.take_profit_price,
        sl_price=prot.stop_price,
        tp_status=None,  # v1: 推断
        sl_status=prot.stop_status.value,
        triggered_order="SL" if prot.stop_status == StopStatus.TRIGGERED else None,
        updated_at_ms=self._clock.timestamp_ms(),
    )
    try:
        self._store.save_bracket_status(status)
    except Exception:
        logger.error("Failed to save bracket_orders", exc_info=True)
```

| 事件 | 是否写入 | 说明 |
|------|---------|------|
| register_protection() | 写入 | 初始记录 |
| OrderAccepted (SL) | 写入 | sl_status = ACTIVE |
| OrderFilled (SL) | 写入 | sl_status = TRIGGERED, triggered_order = "SL" |
| _escalate() | 写入 | sl_status = FAILED |
| _check_local_trigger() → TRIGGERED | 写入 | triggered + trigger_snapshot |
| _cleanup() | 不写入 | Redis DEL，但 SQLite 保留历史记录 |

---

## 9. Take Profit 订单管理 (改造)

### 9.1 当前状态

Protection dataclass 有 `take_profit_price` 和 `take_profit_order_id` 字段，但当前代码只提交止损（SL）订单，不提交止盈（TP）订单。

### 9.2 v1 方案: TP 推断 + 可选提交

```python
# v1: 止盈由策略信号的 take_profit 字段传入
# 但不一定提交交易所 TP 订单（取决于配置）

def register_protection(
    self, position_id, instrument_id, strategy_id, direction,
    quantity, stop_price, take_profit_price=None,
    submit_tp_order: bool = False,  # NEW: 是否提交 TP 交易所订单
) -> None:
    prot = Protection(...)
    self._protections[position_id] = prot

    # 始终提交 SL
    self._submit_stop(prot)

    # 可选提交 TP
    if submit_tp_order and take_profit_price is not None:
        self._submit_take_profit(prot)

    # Redis + DecisionStore 同步
    self._sync_bracket_to_redis(prot)
    self._sync_bracket_to_store(prot)
```

### 9.3 tp_status 推断逻辑

v1 不从交易所追踪 TP 订单状态，而是从持仓 PnL 和价格推断:

```python
def _infer_tp_status(self, prot: Protection, current_price: Decimal) -> str:
    """推断 TP 状态。"""
    if prot.take_profit_price is None:
        return "N/A"

    if prot.direction == "LONG":
        if current_price >= prot.take_profit_price:
            return "TRIGGERED"
        else:
            return "MONITORING"
    else:  # SHORT
        if current_price <= prot.take_profit_price:
            return "TRIGGERED"
        else:
            return "MONITORING"
```

---

## 10. 部分成交处理 (改造)

### 10.1 问题

如果主订单（开仓）部分成交，止损数量需要调整。

### 10.2 解决方案

```python
def _on_position_event(self, event) -> None:
    if isinstance(event, PositionOpened):
        # 正常: 等待 ExecutionEngine 调用 register_protection()
        ...

    elif isinstance(event, PositionChanged):
        # 部分成交导致持仓数量变化
        prot = self._protections.get(event.position_id)
        if prot is None:
            return

        new_qty = event.quantity
        if new_qty != prot.quantity:
            logger.info(
                "Position %s quantity changed: %s → %s, updating protection",
                event.position_id, prot.quantity, new_qty,
            )
            prot.quantity = new_qty
            # 如果交易所 SL 订单已确认，需要修改数量
            if prot.stop_status == StopStatus.ACTIVE and prot.stop_order_id:
                self._cancel_and_resubmit_stop(prot)

    elif isinstance(event, PositionClosed):
        self._cleanup(event.position_id)

def _cancel_and_resubmit_stop(self, prot: Protection) -> None:
    """撤销旧 SL 订单，用新数量重新提交。"""
    if prot.stop_order_id:
        try:
            self._exec.cancel_order(prot.stop_order_id)
        except Exception:
            pass
        self._stop_order_index.pop(prot.stop_order_id, None)

    prot.stop_status = StopStatus.PENDING
    prot.stop_order_id = None
    prot.exchange_confirmed = False
    prot.retry_count = 0
    prot.submitted_at_ms = self._clock.timestamp_ms()
    prot.touch()
    self._submit_stop(prot)
```

---

## 11. R5 强平时的 Bracket 撤销 (改造)

### 11.1 问题

当 RiskEngine R5 触发强平 (margin 超限)，所有持仓会收到 EXIT 信号并被强制平仓。此时 ProtectionEngine 的 SL 订单需要被撤销，否则平仓后 SL 订单仍挂在交易所。

### 11.2 方案

ProtectionEngine 通过 PositionClosed 事件触发 _cleanup()。R5 强平的流程是:

```
R5 触发 → EXIT SignalEvent → ExecutionEngine → 市价平仓 → PositionClosed
                                                           │
                                                           ▼
                                              ProtectionEngine._cleanup()
                                                - cancel SL order
                                                - delete Redis bracket
                                                - pop from _protections
```

`_cleanup()` 已经处理了取消残余订单。但需要确保:

```python
def _cleanup(self, position_id: str) -> None:
    prot = self._protections.pop(position_id, None)
    if prot is None:
        return

    # 取消残余 SL 订单
    if prot.stop_order_id and prot.stop_status in (StopStatus.PENDING, StopStatus.ACTIVE):
        try:
            self._exec.cancel_order(prot.stop_order_id)
        except Exception:
            pass

    # 取消残余 TP 订单 (NEW)
    if prot.take_profit_order_id:
        try:
            self._exec.cancel_order(prot.take_profit_order_id)
        except Exception:
            pass

    # 清理索引
    if prot.stop_order_id:
        self._stop_order_index.pop(prot.stop_order_id, None)

    # 清理 Redis (NEW)
    self._delete_bracket_from_redis(position_id)

    logger.debug("Protection cleaned up for position %s", position_id)
```

---

## 12. 与其他模块的接口约定

### 12.1 输入接口

| 来源 | 事件/调用 | 说明 |
|------|----------|------|
| ExecutionEngine (M05) | register_protection() | 订单成交后注册保护 |
| ExecutionEngine (M05) | update_stop_price() | 调整止损价格（如移动止损） |
| MessageBus | `events.position.*` | PositionOpened/Changed/Closed |
| MessageBus | `events.order.*` | OrderAccepted/Filled (SL 确认/触发) |
| MessageBus | `events.candle.*` | 本地价格监控 + 距离计算 |

### 12.2 输出接口

| 目标 | 事件/方法 | 说明 |
|------|----------|------|
| ExecutionEngine (M05) | submit_stop_order() | 提交 STOP_MARKET 订单 |
| ExecutionEngine (M05) | cancel_order() | 取消残余保护订单 |
| AlertPublisher | `events.alert` | CRITICAL: SL FAILED + 本地监控 |
| Redis | `state:{node_id}:bracket:{pid}` | bracket HASH 同步 |
| DecisionStore (M07) | save_bracket_status() | bracket_orders 表持久化 |
| WebAPI (M09) | get_protection() | 单持仓保护状态 |

---

## 13. WebSocket 推送的 bracket 字段

### 13.1 positions 快照中的 bracket

WebSocket 2s 快照的 positions 数据中嵌入 bracket:

```json
{
  "type": "snapshot",
  "data": {
    "positions": [
      {
        "position_id": "pos_001",
        "instrument_id": "BTCUSDT",
        "side": "LONG",
        "quantity": "0.1",
        "avg_entry_price": "42000.00",
        "unrealized_pnl": "-50.00",
        "bracket": {
          "sl_price": "40000.00",
          "sl_status": "ACTIVE",
          "tp_price": "45000.00",
          "tp_status": "MONITORING",
          "distance_to_sl_pct": "3.61",
          "distance_to_tp_pct": "8.43"
        }
      }
    ]
  }
}
```

### 13.2 实时告警事件

SL FAILED 时的告警推送:

```json
{
  "type": "event:alert",
  "data": {
    "alert_id": "alert_xxx",
    "level": "CRITICAL",
    "message": "Stop loss FAILED for position pos_001 (BTCUSDT LONG @40000); local monitoring activated",
    "ts": 1740481920000
  }
}
```

---

## 14. 改动文件清单与步骤

### 步骤 1: 改造 ProtectionEngine

| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/risk/protection_engine.py` | **修改** | (1) __init__ 增加 node_id, redis_state_manager, decision_store 参数 (2) _sync_bracket_to_redis/_sync_distances_to_redis/_delete_bracket_from_redis (3) _sync_bracket_to_store (4) _on_candle 增加距离更新 (5) _on_position_event 增加 PositionChanged 处理 (6) _cleanup 增加 TP 取消和 Redis 清理 |

### 步骤 2: 改造 Protection dataclass

| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/risk/protection_engine.py` | **修改** | Protection dataclass 增加 take_profit_status 字段 (可选) |

### 步骤 3: RedisStateManager 增加 bracket 方法

| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/infra/redis_state_manager.py` (或 M01 定义的位置) | **修改** | 增加 delete_bracket() 方法 |

---

## 15. 异常处理

| 异常场景 | 处理方式 |
|----------|----------|
| submit_stop_order 失败 | retry_count++, 最多 3 次, 超过则 _escalate() |
| cancel_order 失败 | try/except 忽略, 交易所可能已自行取消 |
| OrderRejected (SL 被交易所拒绝) | 视为失败, 重试或升级 |
| Redis 写入失败 | try/except, 不影响保护逻辑 (Redis 是展示层) |
| DecisionStore 写入失败 | try/except, 不影响保护逻辑 |
| 距离计算 current_price = 0 | 跳过更新 |
| PositionChanged 后 SL 撤单失败 | 日志 WARN, 保留旧 SL 订单 |
| 本地 MARKET 平仓失败 | CRITICAL 告警, 人工介入 |

---

## 16. 性能目标

| 指标 | 目标 | 说明 |
|------|------|------|
| register_protection 延迟 | < 10ms | 包含交易所下单 (异步) |
| 距离更新 (per candle) | < 1ms | 纯计算 + Redis HSET |
| Redis bracket HSET | < 1ms | 单次 pipeline |
| 本地监控检查 | < 0.1ms | 纯比较 |
| 全部持仓距离更新 | < 10ms | 假设 <= 20 个活跃持仓 |

---

## 17. 验证清单

- [ ] register_protection() 后 SL 订单被提交到交易所
- [ ] OrderAccepted 后 stop_status = ACTIVE
- [ ] OrderFilled 后 stop_status = TRIGGERED
- [ ] 30s 超时后 stop_status = FAILED + local_monitoring = True
- [ ] retry >= 3 次后 _escalate() 发布 CRITICAL 告警
- [ ] FAILED 状态 + 本地价格触发 → MARKET 平仓
- [ ] LONG 本地触发: price <= SL × 1.001
- [ ] SHORT 本地触发: price >= SL × 0.999
- [ ] PositionClosed 后 _cleanup() 取消残余 SL/TP 订单
- [ ] PositionChanged 后 SL 数量自动调整
- [ ] Redis bracket HASH 在 register/update/trigger/cleanup 时同步
- [ ] 距离百分比每 1m K线更新到 Redis
- [ ] LONG distance_to_sl = (current - sl) / current × 100
- [ ] bracket_orders 表在关键状态变化时写入
- [ ] R5 强平时通过 PositionClosed 触发 _cleanup()
- [ ] Redis bracket key 在 _cleanup() 时删除
- [ ] DecisionStore 写入失败不影响保护逻辑
