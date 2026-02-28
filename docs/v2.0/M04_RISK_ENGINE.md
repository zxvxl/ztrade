# M04: RiskEngine -- 可执行技术方案

**模块编号**: M04
**依赖**: M01 (基础设施层), M02 (DataEngine/Cache), M03 (SignalEngine/FilterChain)
**被依赖**: M05 (ExecutionEngine), M06 (ProtectionEngine), M07 (DecisionStore), M09 (WebAPI)
**预估工时**: 4-6h (改造为主，核心逻辑已实现)
**涉及文件**: 5 个修改 + 1 个新建

---

## 1. 模块在系统中的位置

```
SignalEngine (M03)                  WebAPI (M09)
     │ SignalEvent                       │ GET /risk
     ▼                                   │ PUT /config
┌─────────────────────────────────────────────────────┐
│                  M04 RiskEngine                      │
│                                                      │
│  ┌──────────────┐  ┌────────────────┐  ┌──────────┐ │
│  │ R0 PreFilter │  │ 9-Rule Chain   │  │ Position │ │
│  │ (FilterChain)│  │ R1→R4→R7→R9   │  │  Sizer   │ │
│  │              │  │ R2→R3→R5→R6   │  │          │ │
│  │              │  │ MIN_VALUE      │  │          │ │
│  │              │  │ R8 (alert)     │  │          │ │
│  └──────┬───────┘  └───────┬────────┘  └────┬─────┘ │
│         │                  │                │        │
│  ┌──────┴──────────────────┴────────────────┴─────┐  │
│  │              RiskTracer (DecisionStore)         │  │
│  └────────────────────────────────────────────────┘  │
│                                                      │
│  ┌────────────────────────────────────────────────┐  │
│  │ Event Monitoring (_on_candle_for_monitoring)    │  │
│  │ R1 recovery (70%) / R5 forced exit             │  │
│  └────────────────────────────────────────────────┘  │
└──────────────────────────────┬───────────────────────┘
                               │ RiskDecisionEvent
                               ▼
                    ExecutionEngine (M05) + Strategy callback
```

**职责边界**:
- 接收 SignalEvent，执行 R1-R8(+R9) 规则链检查，发布 RiskDecisionEvent
- 维护 READY/HALTED 状态机
- 通过 1m K线监控实现 R1 自动恢复和 R5 强平
- 通过 RiskTracer 将检查过程写入 DecisionStore
- 通过 RuntimeConfig 支持参数热更新

**不负责**:
- R0 预检（由 SignalEngine FilterChain 负责，见 M03）
- 订单执行（由 ExecutionEngine 负责）
- 止损保护（由 ProtectionEngine 负责）
- Redis 状态写入（由 StateManager 负责，RiskEngine 只提供数据）

---

## 2. 设计约束（来自 ADR + V1 架构设计）

| 约束 | 来源 | 说明 |
|------|------|------|
| EXIT 信号绕过所有规则 | V1 $1.2 | 平仓减少风险，无需审批 |
| HALTED 只阻止开仓 | V1 $1.3 | HALTED 时平仓/止损/手动平仓均允许 |
| 回测与实盘共享代码 | ADR-007 | RiskEngine 零分支，通过 IClock/IMessageBus 抽象 |
| 规则有序执行 | V1 $1.3 | 拒绝规则先于缩减规则（fail-fast） |
| 缩减取最小值 | risk-control-system-design $2.4 | 多条缩减规则叠加，取最小 qty |
| R7 硬编码 10x | 附录 B | v1 不可调（杠杆是策略决策，风控只检查） |
| R8 显示 N/A | 附录 B | v2 才支持清算距离数据 |
| R1 自动恢复 70% | 附录 B | 已实现于 risk_engine.py:208-215 |
| 参数热更新有硬底线 | risk-control-system-design $7.1 | R1: [2%, 20%], R7: 不可调 |

---

## 3. 现有代码审计

### 3.1 已实现（无需重写）

| 组件 | 文件 | 行数 | 状态 |
|------|------|------|------|
| RiskEngine 主体 | `ztrade/risk/risk_engine.py` | 468 行 | 核心逻辑完整 |
| EngineState 枚举 | `ztrade/risk/risk_engine.py:61-63` | -- | READY/HALTED |
| 9-Rule Chain 执行 | `ztrade/risk/risk_engine.py:249-342` | -- | 4-Phase 完整 |
| R1 HALTED 恢复 | `ztrade/risk/risk_engine.py:208-215` | -- | 70% 阈值恢复 |
| R5 强平监控 | `ztrade/risk/risk_engine.py:177-200` | -- | EXIT 信号发射 |
| PositionSizer | `ztrade/risk/position_sizer.py` | 67 行 | 固定比例计算 |
| R1-R8 规则 | `ztrade/risk/rules/*.py` | 各30-50行 | 全部实现 |
| RiskTracer | `ztrade/risk/risk_tracing.py` | 374 行 | DecisionStore 集成 |
| RiskDecisionEvent | `ztrade/core/events/risk.py` | 43 行 | frozen dataclass |
| RiskContext | `ztrade/risk/rules/base.py` | 60 行 | 规则输入上下文 |

### 3.2 需要改造的部分

| 项目 | 当前代码 | 目标状态 | 优先级 |
|------|---------|---------|--------|
| R9 策略级总持仓上限 | 不存在 | 新增规则 + 插入 Phase 1 | P1 |
| node_id 传播 | RiskTracer 未传 node_id | save_*_trace 加 node_id 参数 | P0 |
| RuntimeConfig 集成 | update_params() 只更新 R1-R6 | 加 R9 参数读取 | P1 |
| Redis 状态导出 | 无导出接口 | 新增 get_risk_state_for_redis() | P0 |
| WebAPI 风控数据 | 无聚合方法 | 新增 get_rule_usage_pct() 返回各规则使用率 | P0 |
| 告警发布 | R1/R5 只写日志 | 集成 AlertPublisher 发 Redis alert | P1 |
| 策略敞口追踪 | 不存在 | 维护 strategy_exposures dict | P1 |

---

## 4. 状态机

```
                    TradingNode 启动
                         │
                         ▼
                    ┌─────────┐
                    │  READY  │ ◄──── reset_daily_state() [00:00 UTC]
                    └────┬────┘       │
                         │            │
            R1 触发      │            │ daily_loss < R1_limit * 0.7
       (daily_loss>5%)   │            │ (_on_candle_for_monitoring)
                         ▼            │
                    ┌─────────┐       │
                    │ HALTED  │───────┘
                    └─────────┘
                         │
                HALTED 时允许:         HALTED 时拒绝:
                - EXIT 信号            - 所有 OPEN 信号
                - 平仓命令              - LONG/SHORT 信号
                - 止损触发
```

**状态特性**:
- HALTED 是计算状态，不持久化到 Redis（重启后重新计算）
- 每 1m K线检测一次恢复条件（`_on_candle_for_monitoring`）
- 次日 00:00 UTC 由 TradingNode 调用 `reset_daily_state()` 强制恢复

---

## 5. 规则链执行流程

### 5.1 完整检查流程

```
evaluate(SignalEvent)
  │
  ├─ EXIT? ──YES──> APPROVED (直接通过，qty = quantity_hint)
  │
  ├─ HALTED? ──YES──> REJECTED (R1: HALTED)
  │
  ├─ _build_context() → RiskContext
  │
  ├─ PositionSizer.calculate() → initial qty (如无 quantity_hint)
  │
  │   ┌─── Phase 1: 拒绝规则 (fail-fast) ──────────────────┐
  │   │ R1: daily_loss >= 5%         → REJECT + HALTED      │
  │   │ R4: symbol_daily_loss >= 3%  → REJECT               │
  │   │ R7: leverage > 10x          → REJECT               │
  │   │ R9: strategy_exposure >= max → REJECT (NEW)         │
  │   └─────────────────────────────────────────────────────┘
  │
  │   ┌─── Phase 2: 缩减规则 (sequential, take min) ───────┐
  │   │ R2: single_risk > 2%        → REDUCE qty           │
  │   │ R3: symbol_position > 30%   → REDUCE qty           │
  │   │ R5: margin > 80%            → REDUCE qty           │
  │   │ R6: same_direction > 50%    → REDUCE qty           │
  │   └─────────────────────────────────────────────────────┘
  │
  │   ┌─── Phase 3: 最小有效值 ─────────────────────────────┐
  │   │ qty × entry_price < $100    → REJECTED              │
  │   └─────────────────────────────────────────────────────┘
  │
  │   ┌─── Phase 4: 告警 ──────────────────────────────────┐
  │   │ R8: liquidation_distance < 20% → ALERT (不阻止)    │
  │   └─────────────────────────────────────────────────────┘
  │
  └─ triggered_rules 非空? → REDUCED : APPROVED
```

### 5.2 各规则使用率计算（WebAPI 用）

`GET /api/v1/risk/{exchange}?mode=` 需要返回每条规则的 usage_pct（当前值/阈值）。

```python
def get_rule_usage_pct(self) -> list[dict]:
    """返回各规则的使用率百分比，供 WebAPI 和前端展示。"""
    account = self._cache.get_account()
    balance = Decimal(str(account.get("balance", "0")))
    if balance <= 0:
        return []

    used_margin = Decimal(str(account.get("used_margin", "0")))
    all_pnl = self._cache.get_all_daily_pnl()
    account_daily_pnl = sum(all_pnl.values(), Decimal(0))

    # 各维度当前值
    daily_loss_pct = abs(account_daily_pnl) / balance if account_daily_pnl < 0 else Decimal(0)
    margin_pct = used_margin / balance

    # 计算同向敞口
    positions = self._cache.get_all_positions()
    long_exposure = Decimal(0)
    short_exposure = Decimal(0)
    symbol_exposures: dict[str, Decimal] = {}  # symbol → notional

    for pos in positions.values():
        qty = getattr(pos, "quantity", Decimal(0))
        avg_px = getattr(pos, "avg_entry_price", Decimal(0))
        notional = qty * avg_px
        side = str(getattr(pos, "side", ""))
        instrument = getattr(pos, "instrument_id", "")

        symbol_exposures[instrument] = symbol_exposures.get(instrument, Decimal(0)) + notional
        if "LONG" in side:
            long_exposure += notional
        else:
            short_exposure += notional

    same_dir_pct = max(long_exposure, short_exposure) / balance

    return [
        {
            "rule_id": "R1", "name": "Daily Loss Circuit Breaker",
            "usage_pct": float(daily_loss_pct / self._r1._limit * 100) if self._r1._limit > 0 else 0,
            "current_value": f"{float(daily_loss_pct * 100):.2f}%",
            "threshold": f"{float(self._r1._limit * 100):.1f}%",
            "status": "TRIGGERED" if self._state == EngineState.HALTED else "NORMAL",
        },
        # ... R2-R8 类似
        {
            "rule_id": "R5", "name": "Total Margin",
            "usage_pct": float(margin_pct / self._r5._limit * 100) if self._r5._limit > 0 else 0,
            "current_value": f"{float(margin_pct * 100):.2f}%",
            "threshold": f"{float(self._r5._limit * 100):.1f}%",
            "status": "NORMAL",
        },
        {
            "rule_id": "R6", "name": "Same Direction Exposure",
            "usage_pct": float(same_dir_pct / self._r6._limit * 100) if self._r6._limit > 0 else 0,
            "current_value": f"{float(same_dir_pct * 100):.2f}%",
            "threshold": f"{float(self._r6._limit * 100):.1f}%",
            "status": "NORMAL",
        },
        {
            "rule_id": "R8", "name": "Liquidation Distance",
            "usage_pct": None,  # v2
            "current_value": "N/A",
            "threshold": "20%",
            "status": "N/A",
        },
    ]
```

### 5.3 各规则详细逻辑

#### R1: 当日亏损熔断 (Daily Loss Circuit Breaker)

```
触发条件: account_daily_pnl / account_balance <= -5% (已实现盈亏，不含浮动)
执行结果: REJECT + EngineState → HALTED
状态变化: READY → HALTED (全局影响)

计算公式:
  loss_pct = account_daily_pnl / account_balance
  if loss_pct <= -R1_limit:  # default -5%
      → REJECT + HALTED

恢复机制 (代码位置: risk_engine.py:208-215):
  - 途径 1: _on_candle_for_monitoring() 每 1m K线检测
    if daily_loss_pct < R1_limit * 0.7:  # 亏损回撤到阈值的 70% 以下
        → HALTED → READY (自动恢复)
  - 途径 2: reset_daily_state() 由 TradingNode 在 00:00 UTC 调用
    → HALTED → READY + 清零 daily_pnl

HALTED 时的行为:
  ✓ EXIT 信号: 直接 APPROVED (平仓减少风险)
  ✓ 手动平仓: 通过 CommandHandler CLOSE_POSITION
  ✓ 止损触发: ProtectionEngine 正常执行
  ✗ LONG/SHORT 信号: REJECTED (R1: HALTED)
  ✗ 外部 webhook 开仓: REJECTED

R1 触发时的强平 (代码位置: risk_engine.py:223-239):
  HALTED 后遍历所有活跃持仓 → 发射 EXIT SignalEvent
  → close_reason = "R1_halt"
```

**当前代码实现**:
```python
# ztrade/risk/rules/r1_daily_loss.py
class R1DailyLoss(BaseRule):
    rule_id = "R1"
    def __init__(self, limit=Decimal("0.05")): ...
    def check(self, qty, ctx):
        loss_pct = ctx.account_daily_pnl / ctx.account_balance
        if loss_pct <= -self._limit:
            return RuleResult(rule_id="R1", outcome=REJECT, reason=...)
        return RuleResult(rule_id="R1", outcome=PASS)
```

#### R2: 单笔风险上限 (Single Trade Risk)

```
触发条件: qty × |entry_price - stop_loss| > account_balance × 2%
执行结果: REDUCE qty (缩减到合规数量)
状态变化: 无 (不影响 EngineState)

计算公式:
  price_risk = |entry_price - stop_loss|
  max_risk_amount = balance × R2_limit  # default 2%
  max_qty = max_risk_amount / price_risk

  if qty > max_qty:
      qty = max_qty  # REDUCE
  else:
      → PASS

最小有效值检查:
  缩减后 qty × entry_price < $100 USDT → Phase 3 REJECTED

关键约束:
  - stop_loss 必须存在 (R0 已保证)
  - price_risk = 0 时 → PASS (除以零保护)
  - balance = 0 时 → PASS
```

**当前代码实现**:
```python
# ztrade/risk/rules/r2_single_risk.py
class R2SingleRisk(BaseRule):
    rule_id = "R2"
    def check(self, qty, ctx, stop_loss=None):
        price_risk = abs(ctx.entry_price - sl)
        max_risk_amount = ctx.account_balance * self._limit
        max_qty = max_risk_amount / price_risk
        if qty <= max_qty: return PASS
        return RuleResult(outcome=REDUCE, adjusted_qty=max_qty)
```

#### R3: 单品种仓位上限 (Symbol Position)

```
触发条件: (current_position_value + new_qty × price) / balance > 30%
执行结果: REDUCE qty
状态变化: 无

计算公式:
  max_position_value = balance × R3_limit  # default 30%
  available = max_position_value - symbol_position_value
  max_qty = available / entry_price

  if available <= 0:
      qty = 0  # REDUCE to 0 → Phase 3 REJECTED
  elif qty > max_qty:
      qty = max_qty  # REDUCE
  else:
      → PASS
```

#### R4: 单品种当日亏损 (Symbol Daily Loss)

```
触发条件: symbol_daily_pnl / account_balance <= -3%
执行结果: REJECT (硬拒绝，不缩减)
状态变化: 无 (不影响 EngineState，只阻止该品种)
恢复: 次日 00:00 UTC 自动重置 (daily_pnl 清零)
```

#### R5: 总保证金上限 (Margin Utilization)

```
触发条件: (used_margin + new_margin) / balance > 80%
执行结果: REDUCE qty
状态变化: 无

计算公式:
  new_margin_per_unit = entry_price / leverage
  max_total_margin = balance × R5_limit  # default 80%
  available_margin = max_total_margin - used_margin
  max_qty = available_margin / margin_per_unit

R5 事中监控 (代码位置: risk_engine.py:177-200):
  _on_candle_for_monitoring() 每 1m 检测:
  if margin_usage_pct > R5_limit:
      → 遍历所有持仓 → 发射 EXIT SignalEvent
      → close_reason = "R5_margin"
```

#### R6: 同向仓位上限 (Same Direction Exposure)

```
触发条件: same_direction_exposure / balance > 50%
执行结果: REDUCE qty
状态变化: 无

计算公式:
  same_dir = sum(notional for pos in positions if pos.side == signal.side)
  max_exposure = balance × R6_limit  # default 50%
  available = max_exposure - same_dir
  max_qty = available / entry_price

假设: 加密货币高度相关，同向视为同一风险
```

#### R7: 最大杠杆限制 (Maximum Leverage)

```
触发条件: configured_leverage > 10x
执行结果: REJECT (硬拒绝，不自动调整杠杆)
状态变化: 无

v1 特殊处理: R7 硬编码 10x，不从 RuntimeConfig 读取
设计理由: 杠杆设置是策略决策，风控只检查不修改
```

#### R8: 清算距离预警 (Liquidation Distance)

```
触发条件: liquidation_distance_pct < 20%
执行结果: ALERT only (不阻止交易)
状态变化: 无

v1 特殊处理: 数据暂不可用 (交易所 API 限制)
  → 前端显示 N/A
  → usage_pct 返回 None
  → v2 再实现
```

### 5.4 RiskDecisionEvent 数据结构

```python
@dataclass(frozen=True)
class RiskDecisionEvent:
    event_id: str                    # UUID
    signal_event: SignalEvent        # 原始信号 (完整引用)
    decision: RiskDecision           # APPROVED | DENIED | REDUCED
    triggered_rules: tuple           # ("R2", "R3") — 触发的规则 ID 列表
    original_quantity: Decimal       # 原始请求数量
    adjusted_quantity: Decimal       # 批准数量 (DENIED 时为 0)
    reason: str                      # 人类可读原因
    risk_snapshot: RiskSnapshot      # 风控指标快照
    ts_event: int                    # IClock 时间戳 (ms)

@dataclass(frozen=True)
class RiskSnapshot:
    account_daily_pnl_pct: Decimal   # 当日亏损百分比
    symbol_daily_pnl_pct: Decimal    # 品种当日亏损百分比
    margin_usage_pct: Decimal        # 保证金使用率
    same_direction_pct: Decimal      # 同向敞口百分比
    liquidation_distance_pct: Decimal # 清算距离 (v2, 默认 1.0 = 安全)
```

### 5.5 risk_check_traces 写入流程

```
evaluate(SignalEvent)
  │
  ├─ tracer.start_risk_check(signal_id, original_qty)
  │   └─ 创建 RiskTraceContext (start_ms, original_qty)
  │
  ├─ 每条规则检查后:
  │   tracer.record_rule_check(signal_id,
  │       rule_id="R1", rule_name="Daily Loss",
  │       outcome="PASS" | "REJECT" | "REDUCE",
  │       threshold="5.0%", current_value="3.2%",
  │       percentage=64.0,  # 3.2/5.0 * 100
  │       adjusted_qty=...,  # REDUCE 时
  │   )
  │
  ├─ 构建 RiskDecisionEvent
  │
  └─ tracer.complete_risk_check(decision_event, risk_snapshot)
      │
      ├─ 创建 RiskCheckTrace
      │   trace_id = signal_id
      │   final_decision = "APPROVED" | "DENIED" | "REDUCED"
      │   final_quantity, original_quantity
      │   rule_checks = [RuleCheckDetail, ...]  (按执行顺序)
      │   triggered_rules = ["R2", "R3"]
      │   risk_snapshot = {...}
      │   check_start_ms, check_end_ms
      │
      └─ store.save_risk_check_trace(trace)  → SQLite decisions.db
```

### 5.6 缩减规则叠加示例

```
信号: LONG BTCUSDT, requested_qty = 10

Phase 1 (拒绝规则):
  R1: daily_loss = -3.2% < -5%  → PASS
  R4: BTCUSDT_daily_loss = -1% < -3%  → PASS
  R7: leverage = 5x < 10x  → PASS
  R9: strategy_exposure = 12% < 25%  → PASS

Phase 2 (缩减规则):
  R2: single_risk = 10 × $2500 / $10000 = 250% > 2%
      → max_qty = $10000 × 2% / $2500 = 0.08
      → REDUCE to qty = 0.08
      → triggered: ["R2"]

  R3: symbol_position = ($1500 + 0.08 × $42000) / $10000 = 18.36% < 30%
      → PASS

  R5: margin = ($6500 + 0.08 × $42000 / 5) / $10000 = 71.72% < 80%
      → PASS

  R6: same_dir = ($3500 + 0.08 × $42000) / $10000 = 68.6% > 50%
      → max_qty = ($10000 × 50% - $3500) / $42000 = 0.0357
      → REDUCE to qty = min(0.08, 0.0357) = 0.0357
      → triggered: ["R2", "R6"]

Phase 3 (最小有效值):
  notional = 0.0357 × $42000 = $1499.4 >= $100  → PASS

Phase 4 (告警):
  R8: N/A  → PASS

结果: REDUCED
  original_qty = 10, approved_qty = 0.0357
  triggered_rules = ("R2", "R6")
```

---

## 6. 新增: R9 策略级总持仓上限

### 6.1 文件: `ztrade/risk/rules/r9_strategy_exposure.py`

```python
"""R9: Strategy Total Exposure Limit (策略级总持仓上限).

Check:  strategy_total_exposure / account_balance <= strategy_max_exposure
Action: REJECT (不缩减，整体拒绝)

设计背景: 网格策略每次入场单独看不违反 R2，但累积 20 层后总敞口可能过大。
R9 从策略维度整体控制。
"""

from decimal import Decimal
from typing import Optional

from .base import BaseRule, RiskContext, RuleOutcome, RuleResult


class R9StrategyExposure(BaseRule):
    rule_id = "R9"

    def __init__(self, strategy_exposures: Optional[dict] = None) -> None:
        # strategy_id -> {"current": Decimal, "max": Decimal}
        self._exposures = strategy_exposures or {}

    def update_exposures(self, exposures: dict) -> None:
        """由 RiskEngine 在订单成交/持仓变更时更新。"""
        self._exposures = exposures

    def check(
        self,
        qty: Decimal,
        ctx: RiskContext,
        strategy_id: str = "",
    ) -> RuleResult:
        if not strategy_id or strategy_id not in self._exposures:
            return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)

        if ctx.account_balance <= 0:
            return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)

        exposure = self._exposures[strategy_id]
        current_pct = exposure["current"]
        max_pct = exposure["max"]

        # 加上新订单后的预期敞口
        new_notional = qty * ctx.entry_price
        new_pct = current_pct + (new_notional / ctx.account_balance)

        if new_pct > max_pct:
            return RuleResult(
                rule_id=self.rule_id,
                outcome=RuleOutcome.REJECT,
                reason=(
                    f"Strategy '{strategy_id}' exposure {new_pct:.2%} "
                    f"exceeds limit {max_pct:.2%} "
                    f"(current: {current_pct:.2%}, adding: {new_notional:.2f})"
                ),
            )
        return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)
```

### 6.2 RiskEngine 集成

```python
# risk_engine.py 改造点

# __init__ 新增:
self._r9 = R9StrategyExposure()

# Phase 1 拒绝规则链改为:
for rule in (self._r1, self._r4, self._r7, self._r9):
    result = rule.check(
        qty, ctx,
        **({"strategy_id": event.strategy_id} if rule.rule_id == "R9" else {}),
    )
    # ... 同现有逻辑

# 新增: 订阅 position 事件更新策略敞口
self._bus.subscribe("events.position.*", self._on_position_for_exposure)

def _on_position_for_exposure(self, event) -> None:
    """更新策略敞口追踪。"""
    # 从 Cache 重新计算各策略的当前敞口百分比
    self._r9.update_exposures(self._calculate_strategy_exposures())
```

---

## 7. 改造: node_id 传播

### 7.1 RiskTracer node_id 支持

```python
# risk_tracing.py 改造
class RiskTracer:
    def __init__(self, store=None, node_id: str = "unknown") -> None:
        self._store = store
        self._node_id = node_id  # 新增

    def trace_signal(self, signal, market_snapshot, ...):
        trace = SignalTrace(
            ...
            node_id=self._node_id,  # 新增: 传播到 DecisionStore
        )
```

### 7.2 RiskEngine 初始化改造

```python
# risk_engine.py 改造
class RiskEngine:
    def __init__(
        self,
        clock: IClock,
        bus: IMessageBus,
        cache: Cache,
        node_id: str = "unknown",    # 新增
        ...
    ) -> None:
        self._node_id = node_id
        # RiskTracer 传 node_id
        self._tracer = RiskTracer(store=None, node_id=node_id)
```

---

## 8. 改造: Redis 状态导出

### 8.1 新增方法: get_risk_state_for_redis()

供 StateManager 定时调用，写入 `state:{node_id}` HASH 的 engine_state 字段。

```python
def get_risk_state_for_redis(self) -> dict:
    """返回 Redis 状态字段，供 StateManager 写入。"""
    return {
        "engine_state": self._state.value,  # "READY" | "HALTED"
    }
```

### 8.2 新增方法: get_daily_stats()

供 WebAPI `GET /api/v1/risk/{exchange}?mode=` 使用。

```python
def get_daily_stats(self) -> dict:
    """返回当日风控统计。"""
    return {
        "engine_state": self._state.value,
        "halted_since": self._halted_since_ms,  # 新增字段
        "rules": self.get_rule_usage_pct(),
    }
```

---

## 9. 改造: AlertPublisher 集成

### 9.1 R1 HALTED 时发布告警

```python
# risk_engine.py — _on_signal_event 或 evaluate 中 R1 触发时

if rule.rule_id == "R1":
    self._state = EngineState.HALTED
    self._halted_since_ms = self._clock.timestamp_ms()

    # 新增: 发布告警
    alert = AlertEvent(
        alert_id=str(uuid.uuid4()),
        level=AlertLevel.CRITICAL,
        exchange="",
        message=f"R1 daily loss circuit breaker triggered ({result.reason})",
        ts_event=self._clock.timestamp_ms(),
    )
    self._bus.publish("events.alert", alert)
```

### 9.2 R1 恢复时发布告警

```python
# _on_candle_for_monitoring 中恢复时

if self._state == EngineState.HALTED:
    if daily_loss_pct < r1_limit * Decimal("0.7"):
        self._state = EngineState.READY
        self._halted_since_ms = None

        # 新增: 发布恢复告警
        alert = AlertEvent(
            alert_id=str(uuid.uuid4()),
            level=AlertLevel.INFO,
            exchange="",
            message="R1 circuit breaker recovered (daily loss retreated below 70% threshold)",
            ts_event=self._clock.timestamp_ms(),
        )
        self._bus.publish("events.alert", alert)
```

---

## 10. 配置管理

### 10.1 RuntimeConfig 参数映射

| Redis 字段 | 规则 | 类型 | 默认值 | AI 可调范围 |
|-----------|------|------|--------|-----------|
| max_daily_loss_pct | R1 | % | 5.0 | [2, 10] |
| single_risk_pct | R2 | % | 2.0 | [0.5, 3] |
| max_symbol_position_pct | R3 | % | 30.0 | [10, 40] |
| symbol_daily_loss_pct | R4 | % | 3.0 | - |
| max_margin_utilization | R5 | % | 80.0 | [50, 90] |
| same_dir_exposure_pct | R6 | % | 50.0 | [30, 60] |

### 10.2 update_params() 改造

```python
def update_params(self) -> None:
    rt = self._runtime_config
    if rt is None:
        return

    def _pct(key: str, default: float) -> Decimal:
        return Decimal(str(rt.get(key, default) / 100.0))

    self._r1 = R1DailyLoss(limit=_pct("max_daily_loss_pct", 5.0))
    self._r2 = R2SingleRisk(limit=_pct("single_risk_pct", 2.0))
    self._r3 = R3SymbolPosition(limit=_pct("max_symbol_position_pct", 30.0))
    self._r4 = R4SymbolDailyLoss(limit=_pct("symbol_daily_loss_pct", 3.0))
    self._r5 = R5Margin(limit=_pct("max_margin_utilization", 80.0))
    self._r6 = R6SameDirection(limit=_pct("same_dir_exposure_pct", 50.0))
    # R7 硬编码 10x，不从 RuntimeConfig 读取
    # R8 v2，不需要配置
    # R9 策略敞口从策略配置读取，不从 RuntimeConfig
    logger.info("RiskEngine rules updated from RuntimeConfig")
```

### 10.3 硬底线验证

```python
def _validate_config(self, config: dict) -> None:
    """验证配置值在安全范围内。"""
    checks = [
        ("max_daily_loss_pct", 2.0, 20.0),
        ("single_risk_pct", 0.5, 3.0),
        ("max_symbol_position_pct", 10.0, 40.0),
        ("max_margin_utilization", 50.0, 90.0),
        ("same_dir_exposure_pct", 30.0, 60.0),
    ]
    for key, lo, hi in checks:
        val = config.get(key)
        if val is not None and not (lo <= float(val) <= hi):
            raise ValueError(f"{key}={val} out of allowed range [{lo}, {hi}]")
```

---

## 11. 与其他模块的接口约定

### 11.1 输入接口

| 来源 | 事件/调用 | 说明 |
|------|----------|------|
| SignalEngine (M03) | `events.signal.*` | SignalEvent 进入 9-Rule Chain |
| MessageBus | `events.candle.*.1m` | 1m K线触发 R1 恢复 / R5 强平监控 |
| MessageBus | `events.position.*` | 持仓变更触发策略敞口更新 (R9) |
| RuntimeConfig | `update_params()` | 参数热更新 |
| TradingNode | `reset_daily_state()` | 00:00 UTC 日重置 |

### 11.2 输出接口

| 目标 | 事件/方法 | 说明 |
|------|----------|------|
| ExecutionEngine (M05) | `events.risk_decision.*` | APPROVED/REDUCED 的 RiskDecisionEvent |
| Strategy (via M03) | `events.risk_decision.*` | REJECTED/REDUCED 的 RiskDecisionEvent 回调 |
| DecisionStore (M07) | RiskTracer.complete_risk_check() | 持久化检查记录 |
| AlertPublisher | `events.alert` | R1 HALTED/恢复, R5 强平, R8 预警 |
| WebAPI (M09) | get_daily_stats() | 风控状态和使用率 |
| WebAPI (M09) | get_rule_usage_pct() | 各规则使用率百分比 |
| StateManager | get_risk_state_for_redis() | engine_state 写入 Redis |

---

## 12. 改动文件清单与步骤

### 步骤 1: 新建 R9 规则

| 文件 | 操作 | 说明 |
|------|------|------|
| `ztrade/risk/rules/r9_strategy_exposure.py` | **新建** | 策略级总持仓上限规则 |
| `ztrade/risk/rules/__init__.py` | **修改** | 添加 R9StrategyExposure export |

### 步骤 2: 改造 RiskEngine

| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/risk/risk_engine.py` | **修改** | (1) node_id 参数 (2) R9 集成 (3) AlertPublisher (4) get_daily_stats/get_rule_usage_pct (5) _halted_since_ms 字段 |

### 步骤 3: 改造 RiskTracer

| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/risk/risk_tracing.py` | **修改** | node_id 传播 |

### 步骤 4: 改造 RiskContext (可选)

| 文件 | 操作 | 说明 |
|------|------|------|
| `ztrade/risk/rules/base.py` | **修改** | RiskContext 新增 strategy_id 字段 (R9 需要) |

---

## 13. DecisionStore 并发写入

### 13.1 问题

TradingNode (写 risk_check_traces) 和 WebAPI (读 signal_traces/risk_check_traces) 共享同一个 SQLite 文件 `decisions.db`。

### 13.2 解决方案

```
TradingNode (writer)              WebAPI (reader)
      │                                │
      │ RiskTracer.complete_risk_check  │ GET /api/v1/decisions
      │      ↓                         │      ↓
      │ store.save_risk_check_trace()  │ store.get_full_trace()
      │      ↓                         │      ↓
      │ SQLite WAL write               │ SQLite WAL read
      │                                │
      └───────── decisions.db ─────────┘
                 WAL mode
                 busy_timeout=5000ms
```

**关键配置** (由 DecisionStore M07 负责):
- `PRAGMA journal_mode=WAL` — 读写不互斥
- `PRAGMA busy_timeout=5000` — 写冲突时等待 5s 再 SQLITE_BUSY
- WebAPI 使用 readonly connection — `uri=file:decisions.db?mode=ro`
- 单写多读模型 — TradingNode 是唯一写入者

**RiskEngine 端保证**:
- RiskTracer 写入在 `complete_risk_check()` 中同步执行
- 写入失败时 try/except 捕获，不影响 RiskDecisionEvent 发布
- 日志记录写入延迟 (> 10ms 时 WARN)

---

## 14. 风控参数热加载 (config:{node_id}:risk)

### 14.1 加载流程

```
Redis HASH: config:{node_id}:risk
  │
  │ WebAPI PUT /api/v1/config/{exchange}/risk
  │ 或 AI Agent 修改
  │
  ▼
┌──────────────────────────────────────┐
│ RuntimeConfig (Polling / Pub/Sub)    │
│                                      │
│ 1. WebAPI 写入 Redis HASH            │
│ 2. RuntimeConfig 检测到变化          │
│ 3. 调用 RiskEngine.update_params()   │
│                                      │
│ 时序:                                │
│ t=0  WebAPI 写入 config:*:risk       │
│ t≤2s RuntimeConfig 轮询检测          │
│ t≤2s update_params() 更新规则实例    │
│ t≤2s 新参数生效                       │
└──────────────────────────────────────┘
```

### 14.2 热加载安全保证

```python
def update_params(self) -> None:
    """Rebuild rule instances from RuntimeConfig."""
    rt = self._runtime_config
    if rt is None:
        return

    # 1. 先验证 (不合法则抛异常，不更新)
    self._validate_config(rt.as_dict())

    # 2. 原子性替换 (Python GIL 保证单线程安全)
    self._r1 = R1DailyLoss(limit=_pct("max_daily_loss_pct", 5.0))
    self._r2 = R2SingleRisk(limit=_pct("single_risk_pct", 2.0))
    # ... 其他规则

    # 3. 日志记录变更
    logger.info("RiskEngine rules updated: %s", rt.as_dict())

    # 4. 发布参数变更告警 (可选)
    alert = AlertEvent(
        alert_id=str(uuid.uuid4()),
        level=AlertLevel.INFO,
        exchange="",
        message="Risk parameters updated",
        ts_event=self._clock.timestamp_ms(),
    )
    self._bus.publish("events.alert", alert)
```

### 14.3 HALTED 状态不受参数更新影响

```
场景: R1 limit 从 5% 改为 10%，当前 daily_loss = -6%
  - 如果当前已 HALTED: 不自动恢复
    (恢复条件由 _on_candle_for_monitoring 独立检测: loss < new_limit * 0.7)
  - 下次 1m K线时: 6% < 10% × 0.7 = 7% → 恢复 READY
  - 安全侧设计: 参数放宽不立即解除熔断，而是等待下一个监控周期确认
```

---

## 15. 异常处理

| 异常场景 | 处理方式 |
|----------|----------|
| Cache.get_account() 返回空 | balance=0, 所有百分比规则 PASS (安全侧) |
| PositionSizer 返回 None/0 | REJECTED (计算数量为零) |
| R1 检查中 balance=0 | PASS (无法计算百分比，不触发熔断) |
| RuntimeConfig 参数超出硬底线 | raise ValueError, 配置不更新 |
| RiskTracer store 为 None | 降级: 不写 DecisionStore，风控正常运行 |
| 策略敞口数据缺失 | R9 PASS (无数据时不阻止交易) |
| DecisionStore 写入超时 | try/except 捕获，日志 WARN，不影响 RiskDecisionEvent |
| MessageBus.publish 失败 | 不应发生 (同步调用)，但有 try/except 保护 |
| entry_price = 0 (无K线数据) | 所有需要 entry_price 的规则 PASS (安全侧) |

---

## 16. 性能目标

| 指标 | 目标 | 说明 |
|------|------|------|
| 单信号检查延迟 | < 1ms | 全部内存计算，无 I/O |
| 10s 内处理信号数 | >= 100 | 远超需求 (实际信号率 < 10/min) |
| DecisionStore 写入 | < 5ms | SQLite WAL 模式 |
| 监控循环 (1m K线) | < 10ms | 包含全持仓遍历 |
| 参数热更新生效 | < 2s | RuntimeConfig 轮询间隔 |

---

## 17. 验证清单

- [ ] EXIT 信号直接 APPROVED，不走任何规则
- [ ] HALTED 状态拒绝 LONG/SHORT，允许 EXIT
- [ ] R1 触发后进入 HALTED，所有后续 OPEN 被拒绝
- [ ] R1 恢复: daily_loss < limit * 0.7 时自动 READY
- [ ] 多条缩减规则叠加: qty 取最小值
- [ ] qty * price < $100 USDT 时 REJECTED
- [ ] R8 触发只发 ALERT，不阻止交易
- [ ] R9 策略敞口超限时 REJECTED
- [ ] update_params() 后新阈值立即生效
- [ ] 硬底线验证拒绝非法配置
- [ ] RiskDecisionEvent 正确发布到 MessageBus
- [ ] RiskTracer 写入 DecisionStore 包含 node_id
- [ ] R1 HALTED/恢复时发布 AlertEvent
- [ ] get_rule_usage_pct() 返回完整的 R1-R8 使用率
