# 模块 ⑤ ExecutionEngine — 可执行技术方案

**模块编号**: M05
**依赖**: M01（CacheKey, Enums, node_id）, M02（Cache）, M04（RiskDecisionEvent）
**被依赖**: M06 ProtectionEngine, M07 DecisionStore, M08 CommandHandler, M09 WebAPI
**预估工时**: 5-7h
**涉及文件**: 4 个修改 + 1 个新增

---

## 1. 模块在系统中的位置

```
┌──────────────────────────────────────────────────────────────────────────┐
│                           TradingNode                                    │
│                                                                          │
│  ┌────────────┐     ┌────────────┐     ┌──────────────────────────────┐  │
│  │ SignalEngine│────▶│ RiskEngine │────▶│ events.risk_decision.*       │  │
│  │ (M03)      │     │ (M04)      │     │ RiskDecisionEvent(APPROVED)  │  │
│  └────────────┘     └────────────┘     └──────────────┬───────────────┘  │
│                                                       │                  │
│                                                       ▼                  │
│  ┌════════════════════════════════════════════════════════════════════┐   │
│  ║                    M05 ExecutionEngine                             ║   │
│  ║                                                                   ║   │
│  ║  ┌─────────────┐  ┌────────────────┐  ┌─────────────────────┐    ║   │
│  ║  │ Order       │  │ OrderProcessor │  │ Thread Pool          │    ║   │
│  ║  │ Creation    │  │ (event source) │  │ (submit isolation)   │    ║   │
│  ║  └──────┬──────┘  └───────┬────────┘  └──────────┬──────────┘    ║   │
│  ║         │                 │                      │               ║   │
│  ║         ▼                 ▼                      ▼               ║   │
│  ║  ┌──────────────────────────────────────────────────────────┐    ║   │
│  ║  │        IExecutor (PaperExecutor / BinanceExecutor)       │    ║   │
│  ║  └──────────────────────────────────────────────────────────┘    ║   │
│  ╚════════════════════════════════════════════════════════════════════╝   │
│         │                           │                                    │
│         ▼                           ▼                                    │
│  ┌──────────────┐            ┌──────────────┐                           │
│  │ Cache (L1)   │            │ Redis (L2)   │                           │
│  │ orders dict  │            │ order:{coid} │                           │
│  └──────────────┘            └──────────────┘                           │
│         │                                                                │
│         ├── events.order.{strategy_id} ──▶ Portfolio (M03)               │
│         ├── events.order.{strategy_id} ──▶ ProtectionEngine (M06)        │
│         └── events.order.{strategy_id} ──▶ DecisionStore (M07)           │
│                                                                          │
│  ┌────────────────┐                                                      │
│  │ CommandHandler  │── CLOSE_POSITION ──▶ ExecutionEngine.close_position()│
│  │ (M08)          │                                                      │
│  └────────────────┘                                                      │
└──────────────────────────────────────────────────────────────────────────┘
```

**职责边界**:
- 订阅 `RiskDecisionEvent(APPROVED)` → 创建订单 → 提交到交易所
- 通过 `OrderProcessor` 驱动订单状态机 (event sourcing)
- 维护 `client_order_id` 幂等性（防重复下单）
- 隔离阻塞式 executor 调用（ThreadPool）
- 重试瞬态提交失败（指数退避，最多 3 次）
- 提供 `submit_stop_order()` 给 ProtectionEngine 调用
- 提供 `close_position()` 给 CommandHandler CLOSE_POSITION 命令调用
- 同步订单状态到 Redis `state:{node_id}:order:{coid}`

**不负责**:
- 风控检查（由 RiskEngine 完成，只处理 APPROVED 的信号）
- 仓位管理（由 Portfolio 消费 OrderFilled 事件维护）
- 止盈止损注册（由 ProtectionEngine 在 PositionOpened 后调用）
- 订单对账（由 OrderReconciler 独立运行）

---

## 2. 业务流程

### 2.1 信号→下单 完整链路

```
RiskDecisionEvent(APPROVED)
  │
  ▼
ExecutionEngine._on_risk_decision(event)
  │
  ├─ decision != APPROVED → 忽略
  │
  ├─ 确定订单方向:
  │   ├─ LONG  → side = "BUY"
  │   ├─ SHORT → side = "SELL"
  │   └─ EXIT  → 查找当前持仓 → 反向平仓
  │       └─ 无持仓 → WARNING 日志 → 返回
  │
  ├─ 生成 client_order_id = "ORD-{uuid.hex[:12]}"
  │
  ├─ 创建 OrderInitialized 事件
  │   └─ OrderProcessor.process(init)
  │       ├─ 幂等检查: client_order_id 已存在 → 忽略
  │       ├─ 创建 Order 实体 → Cache.add_order()
  │       └─ MessageBus.publish("events.order.{strategy_id}", init)
  │
  ├─ DecisionStore: 记录 OrderIntent(status=SUBMITTING)     ← M07
  │
  └─ ThreadPool.submit(_submit_with_retry, order)
      │
      ├─ IExecutor.submit_order(order)
      │   ├─ PaperExecutor: 立即 → Submitted → Accepted → Filled
      │   └─ BinanceExecutor: HTTP POST → 等待交易所回调
      │
      ├─ 成功 → return
      │
      └─ 失败:
          ├─ _is_retryable(error) == True:
          │   └─ sleep(0.5 * 2^attempt) → 重试 (最多 3 次)
          └─ 不可重试 / 重试耗尽:
              └─ raise → 上层 ThreadPool 捕获 + 日志
```

### 2.2 订单状态机（Order Entity）

```
                OrderInitialized
                     │
        ┌────────────┼────────────┐
        ▼            ▼            ▼
   OrderDenied  OrderSubmitted  (直接失败场景)
   [DENIED]         │
                    ▼
              OrderAccepted
              [ACCEPTED]
        ┌─────────┼─────────────┐
        ▼         ▼             ▼
   OrderFilled  OrderCanceled  OrderExpired
   [DYNAMIC]   [CANCELED]     [EXPIRED]
        │
        ├─ filled_qty < quantity → PARTIALLY_FILLED
        │     │
        │     ▼ (更多 OrderFilled)
        │     └─ filled_qty >= quantity → FILLED
        │
        └─ filled_qty >= quantity → FILLED (一次性全成)
```

**状态转换表** (来自 `Order.ORDER_STATE_TABLE`):

| 当前状态 | 事件类型 | 新状态 |
|---------|---------|--------|
| INITIALIZED | OrderDenied | DENIED |
| INITIALIZED | OrderSubmitted | SUBMITTED |
| SUBMITTED | OrderAccepted | ACCEPTED |
| SUBMITTED | OrderRejected | REJECTED |
| ACCEPTED | OrderFilled | DYNAMIC (PARTIALLY_FILLED / FILLED) |
| ACCEPTED | OrderCanceled | CANCELED |
| ACCEPTED | OrderExpired | EXPIRED |
| ACCEPTED | OrderUpdated | ACCEPTED |
| PARTIALLY_FILLED | OrderFilled | DYNAMIC (PARTIALLY_FILLED / FILLED) |
| PARTIALLY_FILLED | OrderCanceled | CANCELED |
| PARTIALLY_FILLED | OrderExpired | EXPIRED |

### 2.3 OrderIntent 状态同步（与 M07 DecisionStore）

```
ExecutionEngine                             DecisionStore (M07)
  │                                           │
  ├─ OrderInitialized                         │
  │   └─ intent.transition_to(SUBMITTING)  ──▶│ UPDATE order_intents SET status='SUBMITTING'
  │                                           │
  ├─ OrderSubmitted                           │
  │   └─ intent.transition_to(SUBMITTED)   ──▶│ UPDATE ... SET status='SUBMITTED'
  │                                           │
  ├─ OrderAccepted                            │
  │   └─ (不更新 intent — 中间状态)           │
  │                                           │
  ├─ OrderFilled (partial)                    │
  │   └─ intent.transition_to(PARTIAL_FILLED)─▶│ UPDATE ... SET filled_qty=X
  │                                           │
  ├─ OrderFilled (full)                       │
  │   └─ intent.transition_to(FILLED)      ──▶│ UPDATE ... SET status='FILLED'
  │                                           │
  ├─ OrderRejected                            │
  │   └─ intent.transition_to(REJECTED)    ──▶│ UPDATE ... SET status='REJECTED'
  │                                           │
  └─ OrderCanceled                            │
      └─ intent.transition_to(CANCELLED)   ──▶│ UPDATE ... SET status='CANCELLED'
```

---

## 3. 幂等性设计

### 3.1 client_order_id 防重复

```
OrderProcessor.process(OrderInitialized)
  │
  ├─ event.event_id in self._seen_event_ids?
  │   ├─ YES → return cache.get_order(coid)  (幂等返回)
  │   └─ NO  → self._seen_event_ids.add(event.event_id)
  │
  ├─ cache.get_order(coid) is not None?
  │   ├─ YES → WARNING "Order already exists" → return existing
  │   └─ NO  → 创建 Order(init_event) → cache.add_order(coid, order)
  │
  └─ 保证: 同一 client_order_id 只会创建一次 Order
```

**幂等层级**:

| 层级 | 机制 | 范围 |
|------|------|------|
| L1: event_id | `OrderProcessor._seen_event_ids` (set) | 进程内，防事件重播 |
| L2: client_order_id | `Cache.get_order(coid)` 检查 | 进程内 + Redis，防重复下单 |
| L3: 交易所端 | `newClientOrderId` 参数 | 交易所侧防重复 (Binance 支持) |

### 3.2 EXIT 信号幂等

```
_on_risk_decision(EXIT signal)
  │
  ├─ 查找持仓: cache.get_all_positions()
  │   └─ pos_key = f"{strategy_id}:{instrument_id}"
  │
  ├─ 持仓不存在 → WARNING → return (幂等：多次 EXIT 不报错)
  │
  └─ 持仓存在 → 生成平仓订单
      └─ client_order_id 包含 uuid → 不会与前一个 EXIT 订单冲突
```

---

## 4. 重试策略

### 4.1 指数退避参数

```python
_MAX_SUBMIT_RETRIES = 3
_RETRY_BASE_DELAY_S = 0.5

# 重试延迟序列: 0.5s → 1.0s → 2.0s
delay = _RETRY_BASE_DELAY_S * (2 ** attempt)
```

### 4.2 可重试判定

```python
def _is_retryable(error: Exception) -> bool:
    """仅网络/超时错误可重试，业务拒绝不重试。"""
    msg = str(error).lower()
    retryable_keywords = ("network", "timeout", "urlopen", "connection", "temporary")
    return any(kw in msg for kw in retryable_keywords)

# 不重试的错误:
# - "Insufficient margin"    → 业务错误
# - "Invalid symbol"         → 参数错误
# - "Order would immediately trigger" → 价格不合理
# - HTTP 4xx                 → 客户端错误
```

### 4.3 重试失败处理

```
3 次重试全部失败:
  │
  ├─ logger.error("Order {coid} submit failed permanently")
  ├─ raise exception → ThreadPool 捕获
  ├─ Order 状态停留在 INITIALIZED (未到 SUBMITTED)
  │
  └─ DecisionStore: intent.transition_to(REJECTED, reason="submit_failed_after_3_retries")
     → WebAPI 可查询到失败原因
```

---

## 5. 线程池隔离

### 5.1 架构

```
MessageBus (同步调用)
  │  _on_risk_decision()
  │    → OrderProcessor.process(init)     ← 同步，< 1ms
  │    → ThreadPool.submit(              ← 异步，不阻塞
  │         _submit_with_retry, order)
  │
  ▼
ThreadPoolExecutor(max_workers=2, thread_name_prefix="executor")
  │
  ├─ Thread "executor-0": _submit_with_retry(order_A)
  │   └─ IExecutor.submit_order(order_A)  ← 可能阻塞 1-10s (HTTP)
  │
  └─ Thread "executor-1": _submit_with_retry(order_B)
      └─ IExecutor.submit_order(order_B)  ← 并行执行

shutdown():
  ThreadPool.shutdown(wait=False)  ← 不等待未完成任务
```

**为什么 max_workers=2**:
- v1 最多 3 品种 × 低频信号 ≈ 每分钟 0-2 笔订单
- 2 个线程足够处理并发提交
- 过多线程可能触发交易所限频 (Binance: 10 orders/s)

### 5.2 Paper 模式下的线程池

```
PaperExecutor.submit_order()
  └─ 同步调用 OrderProcessor.process(Submitted/Accepted/Filled)
  └─ 总耗时 < 1ms（无网络 IO）
  └─ 虽然仍在 ThreadPool 中执行，但几乎立即完成
```

---

## 6. Redis 订单状态同步

### 6.1 Redis 写入链路

```
OrderProcessor.process(event)
  │
  ├─ order.apply(event)  → 状态转换
  │
  ├─ Cache.update_order(coid, order)
  │   └─ Cache._sync_to_redis(key, order.to_dict())
  │       └─ HSET state:{node_id}:order:{coid} {mapping}
  │
  └─ MessageBus.publish("events.order.{strategy_id}", event)
```

### 6.2 Redis Order HASH 字段

```
state:binance_live:order:ORD-a1b2c3d4e5f6
{
    "client_order_id":   "ORD-a1b2c3d4e5f6",
    "venue_order_id":    "BINANCE-12345678",
    "instrument_id":     "BTCUSDT",
    "strategy_id":       "macro_btc",
    "side":              "BUY",
    "order_type":        "MARKET",
    "quantity":          "0.5",
    "price":             "",
    "stop_price":        "",
    "filled_qty":        "0.5",
    "avg_px":            "42750.00",
    "status":            "FILLED",
    "bracket_id":        ""
}
```

### 6.3 TTL 策略

| 状态 | TTL | 说明 |
|------|-----|------|
| 活跃 (INITIALIZED → ACCEPTED) | 无 TTL | WebSocket snapshot 需要读取 |
| 终态 (FILLED, CANCELED, EXPIRED, REJECTED, DENIED) | 24h | `_TERMINAL_ORDER_STATUSES` 触发 L1 expiry |
| Redis key | 无 TTL | 由 Cache L1 expiry 后不再更新; 需定期清理脚本 (v2) |

---

## 7. CommandHandler 集成

### 7.1 CLOSE_POSITION 命令

```python
# 命令格式:
{
    "type": "CLOSE_POSITION",
    "instrument_id": "BTCUSDT",
    "strategy_id": "macro_btc",       # 可选，默认平该品种所有策略仓位
    "reason": "manual"                 # 可选，默认 "manual"
}
```

### 7.2 实现代码

```python
# ztrade/execution/execution_engine.py — 新增 close_position 方法

def close_position(
    self,
    instrument_id: str,
    strategy_id: str | None = None,
    reason: str = "manual",
) -> list[str]:
    """手动平仓。由 CommandHandler 的 CLOSE_POSITION 命令调用。

    Args:
        instrument_id: 品种 ID (如 "BTCUSDT")
        strategy_id: 策略 ID (可选, None=平该品种所有仓位)
        reason: 平仓原因 (写入 close_reason 字段)

    Returns:
        创建的 client_order_id 列表
    """
    positions = self._cache.get_all_positions()
    order_ids = []

    for key, pos in positions.items():
        pos_instrument = (
            pos.get("instrument_id", "") if isinstance(pos, dict)
            else getattr(pos, "instrument_id", "")
        )
        pos_strategy = (
            pos.get("strategy_id", "") if isinstance(pos, dict)
            else getattr(pos, "strategy_id", "")
        )

        if pos_instrument != instrument_id:
            continue
        if strategy_id and pos_strategy != strategy_id:
            continue

        # 判断持仓方向 → 反向平仓
        pos_side = (
            pos.get("side", "LONG") if isinstance(pos, dict)
            else getattr(pos, "side", "LONG")
        )
        if hasattr(pos_side, "value"):
            pos_side = pos_side.value
        close_side = "SELL" if pos_side == "LONG" else "BUY"

        # 获取数量
        pos_qty = (
            pos.get("quantity", 0) if isinstance(pos, dict)
            else getattr(pos, "quantity", 0)
        )
        qty = Decimal(str(pos_qty))
        if qty <= 0:
            continue

        coid = f"CLOSE-{uuid.uuid4().hex[:12]}"
        ts = self._clock.timestamp_ms()

        init = OrderInitialized(
            event_id=str(uuid.uuid4()),
            client_order_id=coid,
            instrument_id=instrument_id,
            strategy_id=pos_strategy,
            ts_event=ts,
            ts_init=ts,
            order_type="MARKET",
            side=close_side,
            quantity=qty,
            reduce_only=True,
        )
        order = self._processor.process(init)
        self._thread_pool.submit(self._submit_with_retry, order)
        order_ids.append(coid)

        logger.info(
            "Manual close order %s: %s %s qty=%s reason=%s",
            coid, close_side, instrument_id, qty, reason,
        )

    return order_ids
```

### 7.3 CommandHandler 注册

```python
# ztrade/trading_node/node.py — _register_commands() 新增

from ztrade.core.enums import CommandType

def _register_commands(self) -> None:
    # ... 现有命令 ...
    self._command_handler.register(
        CommandType.CLOSE_POSITION.value,
        self._cmd_close_position,
    )

def _cmd_close_position(self, cmd: dict) -> None:
    """处理 CLOSE_POSITION 命令。"""
    instrument_id = cmd.get("instrument_id", "")
    strategy_id = cmd.get("strategy_id")
    reason = cmd.get("reason", "manual")

    if not instrument_id:
        logger.warning("CLOSE_POSITION: missing instrument_id")
        return

    if self._execution_engine:
        order_ids = self._execution_engine.close_position(
            instrument_id=instrument_id,
            strategy_id=strategy_id,
            reason=reason,
        )
        logger.info(
            "CLOSE_POSITION: %d orders created for %s",
            len(order_ids), instrument_id,
        )
```

---

## 8. 与 ProtectionEngine 的接口

### 8.1 接口调用关系

```
ExecutionEngine                     ProtectionEngine (M06)
  │                                   │
  │  submit_stop_order()  ◀───────────│  register_protection()
  │    → 创建 STOP_MARKET 订单        │    → 需要 ExecutionEngine 引用
  │    → 返回 client_order_id          │
  │                                   │
  │  cancel_order()       ◀───────────│  update_stop_price()
  │    → 取消旧止损单                  │    → 修改止损价: cancel + resubmit
  │                                   │
  │  events.order.* ──────────────────▶│  _on_order_event()
  │    → OrderAccepted                 │    → stop_status = ACTIVE
  │    → OrderFilled                   │    → stop_status = TRIGGERED
  │                                   │
  │  events.position.* ───────────────▶│  _on_position_event()
  │    (Portfolio 发布)                 │    → PositionClosed → cleanup
```

### 8.2 submit_stop_order 签名

```python
def submit_stop_order(
    self,
    instrument_id: str,
    strategy_id: str,
    side: str,               # "BUY" or "SELL"
    quantity: Decimal,
    stop_price: Decimal,
    client_order_id: str | None = None,
) -> str:
    """提交 STOP_MARKET 止损单。

    由 ProtectionEngine 调用。

    Returns:
        实际使用的 client_order_id
    """
```

### 8.3 OrderFilled → ProtectionEngine 注册流程

```
OrderFilled (开仓成交)
  │
  ▼
Portfolio._on_order_event()
  │  → 创建/更新 Position
  │  → publish PositionOpened event
  │
  ▼
ProtectionEngine._on_position_event(PositionOpened)
  │  → 检查 opening_fill.signal → 获取 stop_loss / take_profit 价格
  │  → register_protection(position_id, stop_price=...)
  │       └─ ExecutionEngine.submit_stop_order(...)
```

---

## 9. 异常处理

### 9.1 订单被拒 (OrderRejected)

```
场景: 交易所拒绝订单 (余额不足/价格异常/品种停牌)

处理链路:
  BinanceExecutor → HTTP 4xx → RuntimeError("Binance API error -2010: ...")
    → _submit_with_retry: _is_retryable() == False → raise
    → ThreadPool 捕获异常 → logger.error

  或: 交易所异步回调 OrderRejected
    → OrderProcessor.process(OrderRejected)
    → Order.apply() → status = REJECTED
    → Cache.update_order() → Redis 同步
    → MessageBus.publish("events.order.{strategy_id}", rejected)

后果:
  - Order 进入 REJECTED 终态
  - DecisionStore: intent.transition_to(REJECTED, reason=...)
  - WebAPI 可查询到失败原因
  - ProtectionEngine 不会为此订单注册保护 (因为无 PositionOpened)
```

### 9.2 部分成交 (PARTIALLY_FILLED)

```
场景: 市价单大额订单分多次成交

处理链路:
  每次 OrderFilled (last_qty < remaining):
    → Order.apply() → status = PARTIALLY_FILLED
    → filled_qty += last_qty
    → avg_px 重新计算 (加权平均)
    → Cache.update_order() → Redis 同步

  最后一次 OrderFilled (filled_qty >= quantity):
    → Order.apply() → status = FILLED
    → Portfolio 据此更新持仓

注意:
  - Portfolio 在每次 OrderFilled 时更新持仓 (不等全成)
  - ProtectionEngine 在 PositionOpened 后立即注册保护
  - 部分成交期间，止损单按已成交数量注册
```

### 9.3 超时撤单

```
场景: LIMIT 订单长时间未成交

v1 方案: 不自动撤单
  - LIMIT 订单由策略决定是否撤单 (EXIT 信号)
  - WebAPI 提供手动撤单 API: DELETE /api/v1/orders/{coid}
  - OrderReconciler 定期对账检测僵尸订单

v2 方案 (暂不实现):
  - 可配置 order_ttl_s 参数
  - 超时自动发送 cancel_order()
```

### 9.4 交易所连接断开

```
场景: Live 模式下与交易所 REST API 连接失败

处理:
  BinanceExecutor._signed_post() → URLError("connection refused")
    → _is_retryable() == True → 指数退避重试 (3 次)
    → 3 次全部失败:
        → logger.error("Order submit failed permanently")
        → TradingNode DEGRADED 状态 (通过 ConnectionManager)
        → 新信号仍会产生但下单会持续失败
        → 需要人工干预: 检查网络 / API key
```

---

## 10. 代码框架

### 10.1 ExecutionEngine 改造（核心变更）

**当前代码**: `ztrade/execution/execution_engine.py`
**目标**: 新增 close_position(), Redis 同步, DecisionStore 集成

```python
# ztrade/execution/execution_engine.py — 改造后关键部分

class ExecutionEngine:
    def __init__(
        self,
        clock: IClock,
        bus: IMessageBus,
        cache: Cache,
        executor: IExecutor,
        processor: Optional[OrderProcessor] = None,
        default_leverage: int = 10,
        node_id: str = "",                          # ← 新增 M01
        decision_store: Optional[Any] = None,       # ← 新增 M07
    ) -> None:
        self._clock = clock
        self._bus = bus
        self._cache = cache
        self._executor = executor
        self._processor = processor or OrderProcessor(cache=cache, bus=bus)
        self._leverage = default_leverage
        self._node_id = node_id                      # ← 新增
        self._decision_store = decision_store         # ← 新增

        self._thread_pool = ThreadPoolExecutor(
            max_workers=2, thread_name_prefix="executor",
        )

        if hasattr(executor, 'set_processor'):
            executor.set_processor(self._processor)

        self._bus.subscribe("events.risk_decision.*", self._on_risk_decision)
        logger.info("ExecutionEngine initialized (node_id=%s)", node_id)

    # ---- 新增: 手动平仓 ----

    def close_position(
        self,
        instrument_id: str,
        strategy_id: str | None = None,
        reason: str = "manual",
    ) -> list[str]:
        """手动平仓。返回创建的 client_order_id 列表。"""
        # ... (见 §7.2 完整实现)

    # ---- 改造: 下单后记录 intent ----

    def _on_risk_decision(self, event: RiskDecisionEvent) -> None:
        if event.decision != RiskDecision.APPROVED:
            return

        # ... (现有逻辑: 确定 side, qty, 创建 OrderInitialized) ...

        order = self._processor.process(init)

        # 记录 OrderIntent (M07)
        if self._decision_store:
            self._decision_store.record_order_intent(
                signal_id=signal.signal_id,
                client_order_id=coid,
                instrument_id=signal.instrument_id,
                direction=st_value,
                requested_qty=qty,
                status="SUBMITTING",
            )

        self._thread_pool.submit(self._submit_with_retry, order)
```

### 10.2 OrderProcessor 改造（Redis 同步增强）

当前 `OrderProcessor` 已通过 `Cache.update_order()` 间接写 Redis。
M05 不需要额外修改 OrderProcessor — Redis 同步由 Cache 内部处理。

需要确认的改动: Cache 中 `CacheKey.order()` 使用 `node_id` 而非 `exchange`（依赖 M01）。

### 10.3 TradingNode._stage4_init_engines 改造

```python
# 当前代码:
#   order_processor = OrderProcessor(cache=self._cache, bus=self._bus)
#   self._execution_engine = ExecutionEngine(
#       clock=self._clock, bus=self._bus, cache=self._cache,
#       executor=executor, processor=order_processor,
#   )

# 改为:
order_processor = OrderProcessor(cache=self._cache, bus=self._bus)
self._execution_engine = ExecutionEngine(
    clock=self._clock,
    bus=self._bus,
    cache=self._cache,
    executor=executor,
    processor=order_processor,
    node_id=self._node_id,                           # ← 新增 M01
    decision_store=self._decision_store,             # ← 新增 M07 (可选)
)
```

---

## 11. 并发处理

### 11.1 写入集中原则

```
┌──────────────────────────────────────────────────────────────────────┐
│                    写入方                                            │
│                                                                      │
│  线程 1 (MessageBus 同步):                                           │
│    _on_risk_decision() → OrderProcessor.process(init)               │
│      → Cache.add_order()                                            │
│      → MessageBus.publish()                                          │
│                                                                      │
│  线程 2 (ThreadPool executor-0):                                     │
│    IExecutor.submit_order() → OrderProcessor.process(submitted/...)  │
│      → Cache.update_order()                                          │
│      → MessageBus.publish()                                          │
│                                                                      │
│  ⚠️ 潜在并发: 两个线程可能同时写 OrderProcessor / Cache              │
│  缓解: OrderProcessor._seen_event_ids 是 set (CPython GIL 保护)     │
│         Cache._orders 是 dict (CPython GIL 保护)                     │
│         Redis HSET 是线程安全的 (connection pool)                    │
└──────────────────────────────────────────────────────────────────────┘
```

### 11.2 ThreadPool 异常处理

```python
# ThreadPoolExecutor 中未捕获的异常不会传播到主线程
# 需要通过 Future.result() 或 add_done_callback 获取

# 当前实现: submit() 返回 Future, 但不检查结果
# 改进 (v2): 添加 done_callback 记录失败
```

---

## 12. 改动文件清单与步骤

### 步骤 1: 修改 ExecutionEngine（核心改动）

| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/execution/execution_engine.py` | **修改** | 新增 node_id/decision_store 参数; 新增 close_position(); _on_risk_decision 中 intent 记录 |

**具体改动**:
1. `__init__` 新增 `node_id: str = ""` 和 `decision_store: Optional[Any] = None` 参数
2. 新增 `close_position(instrument_id, strategy_id, reason)` 方法
3. `_on_risk_decision()` 中添加 DecisionStore intent 记录
4. 导入新增: `from ztrade.core.enums import CloseReason` (v2 使用)

### 步骤 2: 修改 TradingNode 初始化

| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/trading_node/node.py` | **修改** | ExecutionEngine 构造参数 + _register_commands 新增 CLOSE_POSITION |

**具体改动**:
1. ExecutionEngine 构造传入 `node_id=self._node_id`
2. `_register_commands()` 新增 CLOSE_POSITION 注册
3. 新增 `_cmd_close_position(self, cmd)` 方法

### 步骤 3: 修改 CommandHandler 命令常量

| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/infra/command_handler.py` | **修改** | 新增 CMD_CLOSE_POSITION 常量 |

**具体改动**:
```python
CMD_CLOSE_POSITION = "CLOSE_POSITION"
```

### 步骤 4: 修改 Cache 序列化（确保 Order 写入 Redis 完整）

| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/infra/cache.py` | **检查** | Order._serialize 方法需覆盖所有字段 |

**现状**: `Cache._serialize()` 已支持 `to_dict()` 和 `__dict__` — 但 Order 实体使用 `_` 前缀私有属性。
**需要**: 为 Order 添加 `to_dict()` 方法（或在 Cache 中特殊处理）。

```python
# ztrade/core/entities/order.py — 新增 to_dict()
def to_dict(self) -> dict[str, str]:
    return {
        "client_order_id": self._client_order_id,
        "venue_order_id": self._venue_order_id or "",
        "instrument_id": self._instrument_id,
        "strategy_id": self._strategy_id,
        "side": self._side,
        "order_type": self._order_type,
        "quantity": str(self._quantity),
        "price": str(self._price) if self._price else "",
        "stop_price": str(self._stop_price) if self._stop_price else "",
        "filled_qty": str(self._filled_qty),
        "avg_px": str(self._avg_px),
        "status": self._status.value,
        "bracket_id": self._bracket_id or "",
    }
```

### 步骤 5: 新增单元测试

| 文件 | 操作 | 说明 |
|------|------|------|
| `tests/unit/test_execution_engine.py` | **新建** | close_position + intent 记录 + 重试 + 幂等 |

---

## 13. 单元测试框架

```python
# tests/unit/test_execution_engine.py

"""ExecutionEngine 单元测试 — 覆盖 M05 所有改动点。"""

import pytest
from decimal import Decimal
from unittest.mock import MagicMock, patch, PropertyMock
from ztrade.core.events.market import SignalEvent, SignalType
from ztrade.core.events.risk import RiskDecision, RiskDecisionEvent, RiskSnapshot
from ztrade.core.events.order import OrderInitialized
from ztrade.execution.execution_engine import ExecutionEngine


@pytest.fixture
def mock_deps():
    clock = MagicMock()
    clock.timestamp_ms.return_value = 1740481920000
    bus = MagicMock()
    cache = MagicMock()
    executor = MagicMock()
    processor = MagicMock()
    return clock, bus, cache, executor, processor


def _make_risk_event(decision=RiskDecision.APPROVED, signal_type=SignalType.LONG):
    signal = SignalEvent(
        signal_id="sig-test001",
        strategy_id="macro_btc",
        instrument_id="BTCUSDT",
        signal_type=signal_type,
        stop_loss=Decimal("40000"),
        ts_event=1740481920000,
    )
    return RiskDecisionEvent(
        event_id="rde-001",
        signal_event=signal,
        decision=decision,
        triggered_rules=(),
        original_quantity=Decimal("0.5"),
        adjusted_quantity=Decimal("0.5"),
        reason="",
        risk_snapshot=RiskSnapshot(
            account_daily_pnl_pct=Decimal("-1.0"),
            symbol_daily_pnl_pct=Decimal("-0.5"),
            margin_usage_pct=Decimal("30.0"),
            same_direction_pct=Decimal("20.0"),
            liquidation_distance_pct=Decimal("50.0"),
        ),
        ts_event=1740481920000,
    )


class TestRiskDecisionHandling:
    """测试 RiskDecisionEvent 处理。"""

    def test_approved_signal_creates_order(self, mock_deps):
        clock, bus, cache, executor, processor = mock_deps
        processor.process.return_value = MagicMock()
        engine = ExecutionEngine(
            clock=clock, bus=bus, cache=cache,
            executor=executor, processor=processor,
        )
        event = _make_risk_event(RiskDecision.APPROVED)
        engine._on_risk_decision(event)

        # OrderInitialized 被处理
        processor.process.assert_called_once()
        init_event = processor.process.call_args[0][0]
        assert isinstance(init_event, OrderInitialized)
        assert init_event.side == "BUY"
        assert init_event.quantity == Decimal("0.5")

    def test_denied_signal_ignored(self, mock_deps):
        clock, bus, cache, executor, processor = mock_deps
        engine = ExecutionEngine(
            clock=clock, bus=bus, cache=cache,
            executor=executor, processor=processor,
        )
        event = _make_risk_event(RiskDecision.DENIED)
        engine._on_risk_decision(event)
        processor.process.assert_not_called()

    def test_exit_signal_closes_position(self, mock_deps):
        clock, bus, cache, executor, processor = mock_deps
        processor.process.return_value = MagicMock()

        # 模拟存在一个 LONG 持仓
        mock_pos = MagicMock()
        mock_pos.side = "LONG"
        mock_pos.quantity = Decimal("0.5")
        cache.get_all_positions.return_value = {"macro_btc:BTCUSDT": mock_pos}

        engine = ExecutionEngine(
            clock=clock, bus=bus, cache=cache,
            executor=executor, processor=processor,
        )
        event = _make_risk_event(RiskDecision.APPROVED, SignalType.EXIT)
        engine._on_risk_decision(event)

        init_event = processor.process.call_args[0][0]
        assert init_event.side == "SELL"  # 反向平仓

    def test_exit_no_position_logs_warning(self, mock_deps):
        clock, bus, cache, executor, processor = mock_deps
        cache.get_all_positions.return_value = {}

        engine = ExecutionEngine(
            clock=clock, bus=bus, cache=cache,
            executor=executor, processor=processor,
        )
        event = _make_risk_event(RiskDecision.APPROVED, SignalType.EXIT)
        engine._on_risk_decision(event)
        processor.process.assert_not_called()


class TestClosePosition:
    """测试手动平仓。"""

    def test_close_long_position(self, mock_deps):
        clock, bus, cache, executor, processor = mock_deps
        processor.process.return_value = MagicMock()

        mock_pos = {
            "instrument_id": "BTCUSDT",
            "strategy_id": "macro_btc",
            "side": "LONG",
            "quantity": "0.5",
        }
        cache.get_all_positions.return_value = {"macro_btc:BTCUSDT": mock_pos}

        engine = ExecutionEngine(
            clock=clock, bus=bus, cache=cache,
            executor=executor, processor=processor,
        )
        order_ids = engine.close_position("BTCUSDT")

        assert len(order_ids) == 1
        assert order_ids[0].startswith("CLOSE-")
        init_event = processor.process.call_args[0][0]
        assert init_event.side == "SELL"

    def test_close_nonexistent_position(self, mock_deps):
        clock, bus, cache, executor, processor = mock_deps
        cache.get_all_positions.return_value = {}

        engine = ExecutionEngine(
            clock=clock, bus=bus, cache=cache,
            executor=executor, processor=processor,
        )
        order_ids = engine.close_position("ETHUSDT")
        assert order_ids == []


class TestRetry:
    """测试重试逻辑。"""

    def test_retryable_error_retries(self, mock_deps):
        clock, bus, cache, executor, processor = mock_deps
        # 前 2 次网络错误, 第 3 次成功
        executor.submit_order.side_effect = [
            RuntimeError("network timeout"),
            RuntimeError("connection refused"),
            None,
        ]
        engine = ExecutionEngine(
            clock=clock, bus=bus, cache=cache,
            executor=executor, processor=processor,
        )
        order = MagicMock()
        order.client_order_id = "test-001"

        with patch("time.sleep"):
            engine._submit_with_retry(order)

        assert executor.submit_order.call_count == 3

    def test_non_retryable_error_raises(self, mock_deps):
        clock, bus, cache, executor, processor = mock_deps
        executor.submit_order.side_effect = RuntimeError("Insufficient margin")

        engine = ExecutionEngine(
            clock=clock, bus=bus, cache=cache,
            executor=executor, processor=processor,
        )
        order = MagicMock()
        order.client_order_id = "test-002"

        with pytest.raises(RuntimeError, match="Insufficient margin"):
            engine._submit_with_retry(order)

        assert executor.submit_order.call_count == 1


class TestStopOrder:
    """测试止损单接口。"""

    def test_submit_stop_order_returns_coid(self, mock_deps):
        clock, bus, cache, executor, processor = mock_deps
        processor.process.return_value = MagicMock()

        engine = ExecutionEngine(
            clock=clock, bus=bus, cache=cache,
            executor=executor, processor=processor,
        )
        coid = engine.submit_stop_order(
            instrument_id="BTCUSDT",
            strategy_id="macro_btc",
            side="SELL",
            quantity=Decimal("0.5"),
            stop_price=Decimal("40000"),
        )
        assert coid.startswith("SL-")
        processor.process.assert_called_once()
```

---

## 14. 性能指标

| 指标 | 目标 | 说明 |
|------|------|------|
| 信号→下单延迟 (Paper) | < 2ms (p99) | OrderProcessor + PaperExecutor 同步 |
| 信号→下单延迟 (Live) | < 500ms (p99) | 含 HTTP 请求, ThreadPool 异步 |
| 并发下单吞吐 | 2 orders/s | ThreadPool max_workers=2 |
| 重试总耗时 (最坏) | < 4s | 0.5 + 1.0 + 2.0 = 3.5s |
| 内存占用 | < 5MB | 活跃订单数 < 100, 24h TTL 清理 |

---

## 15. 验证清单

- [ ] `RiskDecisionEvent(APPROVED, LONG)` → OrderInitialized(side="BUY") 创建
- [ ] `RiskDecisionEvent(DENIED)` → 不创建订单
- [ ] `RiskDecisionEvent(APPROVED, EXIT)` → 反向平仓 (LONG→SELL, SHORT→BUY)
- [ ] EXIT 无持仓 → WARNING 日志, 不创建订单
- [ ] 同一 client_order_id 重复处理 → 幂等返回已有 Order
- [ ] 网络错误 → 指数退避重试 3 次
- [ ] 非网络错误 → 立即失败, 不重试
- [ ] `close_position("BTCUSDT")` → 创建 CLOSE- 前缀 MARKET 订单
- [ ] `close_position()` 无持仓 → 返回空列表
- [ ] `submit_stop_order()` → 创建 SL- 前缀 STOP_MARKET 订单
- [ ] OrderFilled → Cache.update_order() → Redis HSET
- [ ] Order.to_dict() 包含所有必要字段 (13 个字段)
- [ ] CLOSE_POSITION 命令 → CommandHandler 正确分发到 ExecutionEngine
- [ ] ThreadPool shutdown → 不阻塞 (wait=False)
- [ ] Backtest 模式 (PaperExecutor) → 全流程不变

---

## 16. 与后续模块的接口约定

| 后续模块 | 从 M05 获取 | 使用方式 |
|---------|------------|---------|
| M06 ProtectionEngine | `submit_stop_order()`, `cancel_order()` | 提交/取消止损单 |
| M07 DecisionStore | `events.order.*` 事件 | 订阅 OrderFilled/Rejected → 更新 order_intents 状态 |
| M08 CommandHandler | `close_position()` | CLOSE_POSITION 命令调用 |
| M09 WebAPI | Redis `state:{nid}:order:*`, `events.order.*` | 订单列表/详情/WebSocket 推送 |
| Portfolio | `events.order.*` 事件 | 订阅 OrderFilled → 更新持仓和 PnL |
