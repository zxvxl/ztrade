# M03: SignalEngine -- 可执行技术方案

**模块编号**: M03
**依赖**: M01 (基础设施层), M02 (DataEngine/CandleEvent)
**被依赖**: M04 (RiskEngine), M07 (DecisionStore), M09 (WebAPI)
**预估工时**: 2-3h (改造为主，核心逻辑已实现)
**涉及文件**: 3 个修改 + 0 个新建

---

## 1. 模块在系统中的位置

```
DataEngine (M02)
  │ events.candle.{instrument_id}.{interval}
  │ (仅 is_closed=True 的 K线)
  ▼
┌─────────────────────────────────────────────────────┐
│                  M03 SignalEngine                     │
│                                                      │
│  ┌──────────────┐                                    │
│  │  Strategy     │  策略注册表                        │
│  │  Registry     │  strategy_id → BaseStrategy        │
│  │              │  instrument → [strategy_ids]        │
│  └──────┬───────┘                                    │
│         │ on_candle(CandleEvent)                     │
│         ▼                                            │
│  ┌──────────────┐                                    │
│  │  BaseStrategy │  on_candle() → Signal | None       │
│  │  (多个实例)   │  每周期/策略/品种最多 1 个信号      │
│  └──────┬───────┘                                    │
│         │ Signal                                     │
│         ▼                                            │
│  ┌──────────────┐                                    │
│  │ R0 Filter    │  预检:                              │
│  │   Chain      │  - stop_loss 必须存在 (非 EXIT)     │
│  │              │  - LONG: SL < close                 │
│  │              │  - SHORT: SL > close                │
│  └──────┬───────┘                                    │
│         │ SignalEvent                                │
│         ▼                                            │
│  MessageBus.publish("events.signal.{strategy_id}")   │
│                                                      │
│  ┌──────────────┐                                    │
│  │ RiskDecision │  接收 events.risk_decision.*        │
│  │  Router      │  路由回 strategy.on_risk_decision() │
│  └──────────────┘                                    │
└──────────────────────────────────────────────────────┘
         │ SignalEvent
         ▼
    RiskEngine (M04)
```

**职责边界**:
- 管理策略实例的注册、注销、暂停/恢复
- 将 CandleEvent 路由到匹配的策略
- 对策略发出的 Signal 执行 R0 预检（FilterChain）
- 将通过预检的 Signal 转换为 SignalEvent 发布到 MessageBus
- 将 RiskDecisionEvent 路由回对应策略的 `on_risk_decision()` 回调
- 防止策略在 `on_risk_decision()` 回调中重发信号（RuntimeError 防护）

**不负责**:
- K线数据获取和存储（由 DataEngine M02 负责）
- 风控检查 R1-R8（由 RiskEngine M04 负责）
- 订单执行（由 ExecutionEngine M05 负责）
- 策略参数的持久化和热更新（v1 只读）

---

## 2. 设计约束（来自 ADR + V1 架构设计）

| 约束 | 来源 | 说明 |
|------|------|------|
| 策略单线程执行 | ADR-018 | SignalEngine 顺序调用各策略的 on_candle() |
| 所有时间通过 IClock | ADR-009 | 策略不得调用 datetime.now() |
| R0 预检在 FilterChain | V1 §1.2 | 无 stop_loss 或方向错误则拒绝 |
| EXIT 信号不需要 stop_loss | V1 §1.3 | FilterChain 对 EXIT 直接放行 |
| 回测与实盘共享代码 | ADR-007 | SignalEngine 零分支 |
| on_risk_decision 禁止发信号 | risk-control-system-design §3.5 | RuntimeError 强制阻止 |
| 每个 K线/策略/品种 最多 1 信号 | V1 §1.1 | on_candle 返回 Signal 或 None |

---

## 3. 现有代码审计

### 3.1 已实现（无需重写）

| 组件 | 文件 | 行数 | 状态 |
|------|------|------|------|
| SignalEngine 主体 | `ztrade/signal/signal_engine.py` | 227 行 | 核心逻辑完整 |
| FilterChain (R0) | `ztrade/signal/signal_engine.py:40-74` | -- | stop_loss + 方向检查 |
| BaseStrategy 基类 | `ztrade/signal/base_strategy.py` | 125 行 | 完整的抽象基类 |
| Signal 实体 | `ztrade/core/entities/signal.py` | 30 行 | frozen dataclass |
| SignalEvent | `ztrade/core/events/market.py:44-55` | -- | frozen dataclass |
| RiskDecision 路由 | `ztrade/signal/signal_engine.py:215-227` | -- | 路由到 strategy |
| 策略暂停/恢复 | `ztrade/signal/signal_engine.py:144-156` | -- | pause()/resume() |
| 策略异常隔离 | `ztrade/signal/signal_engine.py:170-177` | -- | try/except per strategy |

### 3.2 需要改造的部分

| 项目 | 当前代码 | 目标状态 | 优先级 |
|------|---------|---------|--------|
| R0 增强: 止损距离检查 | 只检查 SL 方向 | 增加 [0.1%, 10%] 距离验证 | P1 |
| R0 增强: HALTED 预检 | 不检查 | 增加 RiskEngine.is_halted 快速检查 | P1 |
| R0 增强: R3 品种仓位预检 | 不检查 | 增加 symbol_exposure >= 30% 快速拦截 | P2 |
| on_risk_decision 防重发 | 无防护 | 增加 _in_risk_callback 标志 | P0 |
| node_id 传播 | 无 | SignalEngine 接受 node_id 参数 | P0 |
| DecisionStore 集成 | 无 signal_traces 写入 | 策略产生信号时写入 signal_traces | P1 |
| 策略列表导出 | 无 | 新增 get_strategies() 供 WebAPI 使用 | P0 |

---

## 4. 业务流程

### 4.1 CandleEvent → SignalEvent 完整流程

```
DataEngine 发布 events.candle.{instrument_id}.{interval}
         │
         ▼
SignalEngine._on_candle(event: CandleEvent)
         │
         ├─ is_closed == False? → 忽略 (只处理已关闭K线)
         │
         ├─ is_paused == True? → 忽略 (引擎暂停中)
         │
         ├─ 查找 instrument_strategies[event.instrument_id]
         │   → 获取订阅该品种的策略列表
         │
         │  ┌─── 遍历每个策略 (顺序执行) ─────────────────────┐
         │  │                                                   │
         │  │  try:                                             │
         │  │    signal = strategy.on_candle(event)             │
         │  │  except Exception:                                │
         │  │    logger.error(..., exc_info=True)               │
         │  │    continue  ← 异常隔离: 不影响其他策略           │
         │  │                                                   │
         │  │  signal is None? → continue (无信号)              │
         │  │                                                   │
         │  │  _process_signal(signal, event)                   │
         │  │    │                                              │
         │  │    ├─ FilterChain.validate(signal, candle)        │
         │  │    │    │                                         │
         │  │    │    ├─ EXIT? → None (直接通过)                │
         │  │    │    ├─ stop_loss is None? → 拒绝              │
         │  │    │    ├─ LONG: SL >= close? → 拒绝              │
         │  │    │    ├─ SHORT: SL <= close? → 拒绝             │
         │  │    │    ├─ 止损距离 < 0.1% 或 > 10%? → 拒绝 [NEW]│
         │  │    │    ├─ RiskEngine.is_halted? → 拒绝 [NEW]     │
         │  │    │    └─ symbol_exposure >= 30%? → 拒绝 [NEW]   │
         │  │    │                                              │
         │  │    ├─ rejection? → log WARNING, continue          │
         │  │    │                                              │
         │  │    ├─ 构建 SignalEvent                            │
         │  │    │   signal_id = signal.signal_id (UUID)        │
         │  │    │   strategy_id, instrument_id, signal_type    │
         │  │    │   stop_loss, take_profit, quantity_hint      │
         │  │    │   ts_event = clock.timestamp_ms()            │
         │  │    │                                              │
         │  │    ├─ [NEW] 写入 signal_traces (DecisionStore)    │
         │  │    │                                              │
         │  │    └─ bus.publish("events.signal.{strategy_id}",  │
         │  │                   signal_event)                   │
         │  └───────────────────────────────────────────────────┘
         │
         └─ 完成
```

### 4.2 RiskDecisionEvent 回调流程

```
RiskEngine 发布 events.risk_decision.{strategy_id}
         │
         ▼
SignalEngine._on_risk_decision(event: RiskDecisionEvent)
         │
         ├─ 从 event.signal_event.strategy_id 找到策略
         │
         ├─ strategy is None? → return (策略已注销)
         │
         ├─ [NEW] self._in_risk_callback = True
         │
         ├─ try:
         │    strategy.on_risk_decision(event)
         │  except Exception:
         │    logger.error(...)
         │
         └─ [NEW] self._in_risk_callback = False (finally)
```

---

## 5. R0 FilterChain 改造

### 5.1 当前实现（保留）

```python
# signal_engine.py:40-74 — 已实现
class FilterChain:
    def validate(self, signal: Signal, candle: CandleEvent) -> Optional[str]:
        if signal.signal_type == SignalType.EXIT:
            return None  # EXIT 直接放行
        if signal.stop_loss is None:
            return "R0: stop_loss is required"
        if signal.signal_type == SignalType.LONG:
            if signal.stop_loss >= candle.close:
                return "R0: LONG stop_loss must be < close"
        elif signal.signal_type == SignalType.SHORT:
            if signal.stop_loss <= candle.close:
                return "R0: SHORT stop_loss must be > close"
        return None
```

### 5.2 新增检查（改造后）

```python
class FilterChain:
    """R0 pre-filter with optional RiskEngine/Portfolio fast checks."""

    def __init__(
        self,
        risk_engine=None,   # Optional[RiskEngine] — 用于 HALTED 检查
        portfolio=None,      # Optional[Portfolio] — 用于品种仓位检查
        min_stop_distance: Decimal = Decimal("0.001"),   # 0.1%
        max_stop_distance: Decimal = Decimal("0.10"),    # 10%
    ) -> None:
        self._risk_engine = risk_engine
        self._portfolio = portfolio
        self._min_stop_distance = min_stop_distance
        self._max_stop_distance = max_stop_distance

    def validate(self, signal: Signal, candle: CandleEvent) -> Optional[str]:
        # EXIT 直接放行
        if signal.signal_type == SignalType.EXIT:
            return None

        # R0-a: stop_loss 必须存在
        if signal.stop_loss is None:
            return "R0: stop_loss is required for non-EXIT signals"

        # R0-b: 方向检查 (已有)
        if signal.signal_type == SignalType.LONG:
            if signal.stop_loss >= candle.close:
                return f"R0: LONG stop_loss ({signal.stop_loss}) must be < close ({candle.close})"
        elif signal.signal_type == SignalType.SHORT:
            if signal.stop_loss <= candle.close:
                return f"R0: SHORT stop_loss ({signal.stop_loss}) must be > close ({candle.close})"

        # R0-b2: 止损距离合理性 [0.1%, 10%] (NEW)
        if candle.close > 0:
            stop_distance = abs(candle.close - signal.stop_loss) / candle.close
            if stop_distance < self._min_stop_distance:
                return (
                    f"R0: stop distance {stop_distance:.4%} below minimum "
                    f"{self._min_stop_distance:.2%}"
                )
            if stop_distance > self._max_stop_distance:
                return (
                    f"R0: stop distance {stop_distance:.4%} exceeds maximum "
                    f"{self._max_stop_distance:.2%}"
                )

        # R0-c: HALTED 快速拦截 (NEW)
        if self._risk_engine is not None and self._risk_engine.is_halted:
            return "R0: RiskEngine is HALTED, all opens blocked"

        # R0-d: 品种仓位快速检查 (NEW, optional)
        if self._portfolio is not None:
            try:
                symbol_exposure = self._portfolio.get_symbol_exposure_pct(
                    signal.instrument_id
                )
                if symbol_exposure >= Decimal("0.30"):  # R3 阈值
                    return (
                        f"R0: symbol {signal.instrument_id} exposure "
                        f"{symbol_exposure:.2%} >= 30% limit"
                    )
            except Exception:
                pass  # 数据不可用时不阻止

        return None
```

### 5.3 R0 设计理由

HALTED 状态下策略可能在一分钟内发出几十个信号，全部涌入 RiskEngine 只为了被拒绝。R0 预检在 FilterChain 层零成本截断，减轻 RiskEngine 负载。

R0-d 品种仓位预检是**可选优化**——如果 Portfolio 引用不可用（如初始化顺序问题），R0-d 会被跳过，R3 规则仍在 RiskEngine 中执行完整检查。

---

## 6. BaseStrategy 接口

### 6.1 当前实现（保留，无需修改）

```python
# base_strategy.py — 核心接口
class BaseStrategy(ABC):
    def __init__(self, clock: IClock) -> None:
        self._clock = clock

    @property
    @abstractmethod
    def strategy_id(self) -> str: ...

    @property
    @abstractmethod
    def instruments(self) -> list[str]: ...

    @abstractmethod
    def on_candle(self, candle: CandleEvent) -> Optional[Signal]: ...

    def on_risk_decision(self, decision: RiskDecisionEvent) -> None:
        """可选覆盖: 接收风控反馈。禁止在此发出新信号。"""
        pass

    def make_signal(
        self, instrument_id, signal_type, stop_loss,
        take_profit=None, quantity=None,
    ) -> Signal:
        """便捷工厂方法: 生成带唯一 ID 和时间戳的 Signal。"""
        return Signal(
            signal_id=str(uuid.uuid4()),
            strategy_id=self.strategy_id,
            instrument_id=instrument_id,
            signal_type=signal_type,
            stop_loss=stop_loss,
            take_profit=take_profit,
            quantity=quantity,
            ts=self._clock.timestamp_ms(),
        )
```

### 6.2 策略示例

```python
class MACrossStrategy(BaseStrategy):
    @property
    def strategy_id(self) -> str:
        return "macross_BTCUSDT"

    @property
    def instruments(self) -> list[str]:
        return ["BTCUSDT"]

    def on_candle(self, candle: CandleEvent) -> Optional[Signal]:
        # 计算 MA 交叉...
        if golden_cross:
            return self.make_signal(
                candle.instrument_id,
                SignalType.LONG,
                stop_loss=candle.close * Decimal("0.98"),  # 2% 止损
                take_profit=candle.close * Decimal("1.04"),  # 4% 止盈
            )
        return None

    def on_risk_decision(self, decision: RiskDecisionEvent) -> None:
        if decision.decision == RiskDecision.DENIED:
            logger.info("Signal rejected by %s", decision.triggered_rules)
            # 可以标记内部状态，下次 on_candle 调整行为
```

---

## 7. 信号去重保证

### 7.1 每 K线/策略/品种 最多 1 个信号

**当前机制**（已满足，无需额外实现）:

```
on_candle(candle) → Signal | None
```

- `on_candle()` 返回值是 `Signal | None`，天然保证每次调用最多产生 1 个信号
- SignalEngine 对每个闭合 K线、每个策略只调用一次 `on_candle()`
- 不存在批量返回多信号的可能

### 7.2 策略内部去重（策略自己负责）

```python
# 策略可以维护内部状态防止连续信号
class MyStrategy(BaseStrategy):
    def __init__(self, clock):
        super().__init__(clock)
        self._last_signal_bar_ts: dict[str, int] = {}  # instrument → ts

    def on_candle(self, candle: CandleEvent) -> Optional[Signal]:
        # 同一品种同一根K线不重复发信号
        last_ts = self._last_signal_bar_ts.get(candle.instrument_id, 0)
        if candle.ts_close == last_ts:
            return None

        signal = self._compute_signal(candle)
        if signal is not None:
            self._last_signal_bar_ts[candle.instrument_id] = candle.ts_close
        return signal
```

---

## 8. on_risk_decision 防重发机制

### 8.1 改造

```python
class SignalEngine:
    def __init__(self, clock, bus, cache) -> None:
        ...
        self._in_risk_callback = False  # NEW: 防重发标志

    def _on_risk_decision(self, event: RiskDecisionEvent) -> None:
        sid = event.signal_event.strategy_id
        strategy = self._strategies.get(sid)
        if strategy is None:
            return

        self._in_risk_callback = True  # NEW
        try:
            strategy.on_risk_decision(event)
        except Exception:
            logger.error("Strategy '%s' raised in on_risk_decision", sid, exc_info=True)
        finally:
            self._in_risk_callback = False  # NEW

    def _process_signal(self, signal, candle) -> None:
        # NEW: 在 on_risk_decision 回调中不允许发信号
        if self._in_risk_callback:
            logger.error(
                "Signal from '%s' rejected: cannot emit signals inside on_risk_decision()",
                signal.strategy_id,
            )
            return
        # ... 原有逻辑
```

**设计理由**: 如果策略在收到 REJECTED 后立即重发信号，可能导致无限循环（信号 → 拒绝 → 重发 → 拒绝...）。通过标志位在 SignalEngine 层阻止，而非依赖策略开发者自觉。

---

## 9. DecisionStore 集成

### 9.1 signal_traces 写入时机

在 `_process_signal()` 中，通过 FilterChain 验证后、发布 SignalEvent 之前，写入 signal_traces 表。

```python
class SignalEngine:
    def __init__(self, clock, bus, cache, decision_store=None, node_id="unknown"):
        ...
        self._store = decision_store  # Optional[DecisionStore]
        self._node_id = node_id

    def _process_signal(self, signal: Signal, candle: CandleEvent) -> None:
        if self._in_risk_callback:
            logger.error(...)
            return

        rejection = self._filter_chain.validate(signal, candle)
        if rejection:
            logger.warning("Signal from '%s' rejected by FilterChain: %s",
                           signal.strategy_id, rejection)
            # 可选: 被 R0 拒绝的信号也写入 signal_traces (标记为 REJECTED)
            return

        signal_event = SignalEvent(
            signal_id=signal.signal_id or str(uuid.uuid4()),
            strategy_id=signal.strategy_id,
            instrument_id=signal.instrument_id,
            signal_type=signal.signal_type,
            stop_loss=signal.stop_loss,
            take_profit=signal.take_profit,
            quantity_hint=signal.quantity,
            ts_event=self._clock.timestamp_ms(),
        )

        # NEW: 写入 signal_traces
        if self._store is not None:
            try:
                self._write_signal_trace(signal, candle, signal_event)
            except Exception:
                logger.error("Failed to write signal_trace", exc_info=True)
                # 不阻止信号发布

        topic = f"events.signal.{signal.strategy_id}"
        self._bus.publish(topic, signal_event)

    def _write_signal_trace(self, signal, candle, signal_event):
        """写入 signal_traces 表。"""
        from ztrade.core.decision_trace import SignalTrace, MarketSnapshot, CandleSnapshot

        direction = signal.signal_type.value  # LONG / SHORT / EXIT

        market_snapshot = MarketSnapshot(
            timestamp_ms=signal_event.ts_event,
            symbol=signal.instrument_id,
            current_price=candle.close,
            bid_price=candle.close,  # 近似
            ask_price=candle.close,  # 近似
            candles={
                candle.interval: CandleSnapshot(
                    interval=candle.interval,
                    open_time_ms=candle.ts_open,
                    open=candle.open,
                    high=candle.high,
                    low=candle.low,
                    close=candle.close,
                    volume=candle.volume,
                )
            },
        )

        trace = SignalTrace(
            trace_id=signal_event.signal_id,
            timestamp_ms=signal_event.ts_event,
            source="INTERNAL",
            strategy_name=signal.strategy_id,
            symbol=signal.instrument_id,
            direction=direction,
            market_snapshot=market_snapshot,
            strategy_params={},  # v1: 策略参数快照待扩展
            reason_text=None,
        )
        self._store.save_signal_trace(trace)
```

---

## 10. 策略管理接口（WebAPI 用）

### 10.1 新增方法

```python
class SignalEngine:
    def get_strategies(self) -> list[dict]:
        """返回所有已注册策略的摘要，供 WebAPI 使用。"""
        result = []
        for sid, strategy in self._strategies.items():
            result.append({
                "strategy_id": sid,
                "instruments": list(strategy.instruments),
                "class_name": type(strategy).__name__,
                "is_paused": self._paused,  # 引擎级暂停
            })
        return result

    def get_strategy_detail(self, strategy_id: str) -> Optional[dict]:
        """返回单个策略详情。"""
        strategy = self._strategies.get(strategy_id)
        if strategy is None:
            return None
        return {
            "strategy_id": strategy_id,
            "instruments": list(strategy.instruments),
            "class_name": type(strategy).__name__,
            "is_paused": self._paused,
        }
```

---

## 11. 与其他模块的接口约定

### 11.1 输入接口

| 来源 | 事件/调用 | 说明 |
|------|----------|------|
| DataEngine (M02) | `events.candle.{iid}.{interval}` | 闭合 K线触发策略扫描 |
| RiskEngine (M04) | `events.risk_decision.*` | 风控决策路由回策略 |
| TradingNode | `register_strategy()` | 注册策略实例 |
| TradingNode | `pause()` / `resume()` | 暂停/恢复信号生成 |
| CommandHandler | `unregister_strategy()` | 停止策略 (STOP_STRATEGY 命令) |

### 11.2 输出接口

| 目标 | 事件/方法 | 说明 |
|------|----------|------|
| RiskEngine (M04) | `events.signal.{strategy_id}` | SignalEvent 进入风控检查 |
| DecisionStore (M07) | save_signal_trace() | 信号溯源记录 |
| WebAPI (M09) | get_strategies() | 策略列表 |
| WebAPI (M09) | get_strategy_detail() | 策略详情 |

---

## 12. 异常处理

| 异常场景 | 处理方式 |
|----------|----------|
| strategy.on_candle() 抛异常 | try/except 隔离，记 ERROR 日志，继续处理其他策略 |
| strategy.on_risk_decision() 抛异常 | try/except 隔离，记 ERROR 日志 |
| DecisionStore 写入失败 | try/except，记 ERROR 日志，不阻止信号发布 |
| FilterChain 内部异常 | 不应发生（纯计算），但仍 try/except 保护 |
| 策略注册重复 ID | raise ValueError |
| 策略内部 submit_signal 调用 | _in_risk_callback 标志阻止，记 ERROR |
| Portfolio 查询失败 (R0-d) | 跳过 R0-d 检查，由 RiskEngine R3 兜底 |

---

## 13. 性能考虑

### 13.1 执行模型

```
N 个策略 × M 个品种 × K 个 K线周期
= 每秒最大调用次数

示例: 3 策略 × 5 品种 × 6 周期(1m/5m/15m/1h/4h/1d)
= 90 次 on_candle 调用/秒 (最大)

实际: 大多数周期不是每秒都有闭合K线
- 1m: 每60秒一次
- 5m: 每300秒一次
- 平均: ~5 次 on_candle 调用/分钟
```

### 13.2 性能目标

| 指标 | 目标 | 说明 |
|------|------|------|
| on_candle 调用延迟 | < 10ms | 策略计算 (含指标) |
| FilterChain 延迟 | < 0.1ms | 纯比较操作 |
| signal_traces 写入 | < 5ms | SQLite WAL |
| 单策略异常不阻塞 | < 100ms | try/except + 日志 |

---

## 14. 改动文件清单与步骤

### 步骤 1: 改造 FilterChain

| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/signal/signal_engine.py` | **修改** | FilterChain 增加构造函数 + R0-b2/R0-c/R0-d |

### 步骤 2: 改造 SignalEngine

| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/signal/signal_engine.py` | **修改** | (1) __init__ 增加 node_id, decision_store 参数 (2) _in_risk_callback 防重发 (3) _write_signal_trace (4) get_strategies/get_strategy_detail |

### 步骤 3: 更新 FilterChain 初始化

| 文件 | 操作 | 说明 |
|------|------|------|
| `ztrade/signal/signal_engine.py` | **修改** | SignalEngine.__init__ 中 FilterChain 接受 risk_engine/portfolio 参数 |

---

## 15. 验证清单

- [ ] CandleEvent.is_closed == False 时不触发策略
- [ ] 引擎暂停时不触发策略
- [ ] EXIT 信号绕过 FilterChain 所有检查
- [ ] 无 stop_loss 的 LONG/SHORT 信号被拒绝
- [ ] LONG SL >= close 被拒绝
- [ ] SHORT SL <= close 被拒绝
- [ ] 止损距离 < 0.1% 被拒绝
- [ ] 止损距离 > 10% 被拒绝
- [ ] HALTED 状态下非 EXIT 信号被 R0 拦截
- [ ] 品种仓位 >= 30% 时被 R0 拦截
- [ ] 策略异常不影响其他策略执行
- [ ] on_risk_decision 中发信号被阻止 (ERROR 日志)
- [ ] SignalEvent 正确发布到 MessageBus
- [ ] signal_traces 写入 DecisionStore
- [ ] DecisionStore 写入失败不阻止信号发布
- [ ] get_strategies() 返回完整策略列表
- [ ] register_strategy 重复 ID 抛 ValueError
- [ ] unregister_strategy 正确清理订阅
