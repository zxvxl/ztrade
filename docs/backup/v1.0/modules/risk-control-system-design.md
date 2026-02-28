# Z-Trade 风控规则体系与策略风险敞口设计

> 风险控制专家输出 | 基于 v7 架构 + ADR-015/016/017/018 + 团队讨论结论

---

## 一、风控体系总览

### 1.1 设计原则

| 原则 | 说明 |
|------|------|
| 仓位即保护，无保护不持仓 | 每个持仓必须有对应止损，ADR-015 核心原则 |
| 风控不可绕过 | 所有开仓（人工/策略/AI）必须经过 RiskEngine |
| 回测与实盘共享风控 | RiskEngine 代码零分支，参数外部化 |
| AI 可收紧不可放松 | AI 可调参但有硬底线，不可突破预设范围 |
| 事前检查 + 事中监控 | 两层风控：同步阻塞检查 + 异步实时监控 |

### 1.2 风控架构位置

```
DataEngine → SignalEngine → SignalFilterChain → RiskEngine → ExecutionEngine → Exchange
                                   ↑                │
                            RiskPreFilter        ├─ APPROVED → OrderEvent → ExecutionEngine
                            (快速预检)           ├─ REJECTED → RiskDecisionEvent → Strategy
                                                 └─ REDUCED  → RiskDecisionEvent → Strategy
                                                                + OrderEvent → ExecutionEngine

事中监控（异步）：
  RiskEngine ←── 订阅 events.order.* / events.position.*
       │
       └── 更新风险指标 + 发告警（不主动交易）
```

### 1.3 风控层级

| 层级 | 范围 | 规则 | 说明 |
|------|------|------|------|
| 账户级 | 整个交易账户 | R1, R5, R6, R8 | 保护账户整体安全 |
| 品种级 | 单个交易品种 | R3, R4 | 防止单品种过度集中 |
| 策略级 | 单个策略实例 | R9 (新增) | 控制策略总敞口 |
| 单笔级 | 单次交易信号 | R2, R7 | 限制单笔风险 |

---

## 二、风控规则体系（9 条规则 + 1 条预检）

### 2.1 规则总览

| 规则 | 名称 | 层级 | 阈值(默认) | 动作 | 检查顺序 |
|------|------|------|-----------|------|---------|
| R0 | 信号预检 | 预检 | - | 拦截 | FilterChain |
| R1 | 当日亏损熔断 | 账户级 | 5% | HALTED+拒绝 | 1 (先拒绝) |
| R4 | 单品种当日亏损 | 品种级 | 3% | 拒绝 | 2 |
| R7 | 最大杠杆限制 | 单笔级 | 10x | 拒绝 | 3 |
| R9 | 策略级总持仓上限 | 策略级 | 按策略配置 | 拒绝 | 4 |
| R2 | 单笔风险上限 | 单笔级 | 2% | 缩减 | 5 (后缩减) |
| R3 | 单品种仓位上限 | 品种级 | 30% | 缩减 | 6 |
| R5 | 总保证金上限 | 账户级 | 80% | 缩减 | 7 |
| R6 | 同向仓位上限 | 账户级 | 50% | 缩减 | 8 |
| R8 | 清算距离预警 | 账户级 | 20% | 仅告警 | 9 (最后) |

### 2.2 检查流程

```
收到 SignalEvent:

0. 平仓信号 → 跳过所有检查 → 直接 APPROVED

1. 开仓信号 → 两阶段检查:

  ┌─────────────────────────────────────────────────────────┐
  │ 阶段 1: 快速预检（FilterChain 中的 RiskPreFilter）      │
  │                                                         │
  │ R0-a: stop_loss 是否存在？              → 缺失则拒绝    │
  │ R0-b: 止损距离是否在 [0.1%, 10%]？      → 超范围则拒绝  │
  │ R0-c: RiskEngine 是否 HALTED？          → 是则拒绝开仓  │
  │ R0-d: 目标品种仓位是否已达 R3 上限？    → 是则拒绝      │
  └─────────────────────────────────────────────────────────┘
                          │ 通过
                          ▼
  ┌─────────────────────────────────────────────────────────┐
  │ 阶段 2: 完整风控（RiskEngine）                          │
  │                                                         │
  │ [拒绝规则 - 任一触发立即拒绝]                            │
  │ R1: 当日亏损熔断 ────────── 触发 → HALTED + REJECTED    │
  │ R4: 单品种当日亏损 ──────── 触发 → REJECTED             │
  │ R7: 最大杠杆限制 ────────── 触发 → REJECTED             │
  │ R9: 策略级总持仓上限 ────── 触发 → REJECTED             │
  │                                                         │
  │ [缩减规则 - 依次缩减数量]                                │
  │ R2: 单笔风险上限 ────────── 触发 → 缩减 qty             │
  │ R3: 单品种仓位上限 ──────── 触发 → 缩减 qty             │
  │ R5: 总保证金上限 ────────── 触发 → 缩减 qty             │
  │ R6: 同向仓位上限 ────────── 触发 → 缩减 qty             │
  │                                                         │
  │ [最小有效值检查]                                         │
  │ approved_qty × price < $100 USDT → REJECTED             │
  │                                                         │
  │ [告警规则 - 不阻止]                                      │
  │ R8: 清算距离预警 ────────── 触发 → 发 WARNING 告警      │
  │                                                         │
  │ 全部通过 → APPROVED                                     │
  └─────────────────────────────────────────────────────────┘
```

### 2.3 各规则详细定义

#### R0: 信号预检（RiskPreFilter）

**位置：** SignalFilterChain 中，在 DuplicateFilter / RateLimitFilter / ExpiryFilter 之后

```python
class RiskPreFilter:
    """风控快速预检 - 在 FilterChain 中执行，避免无效信号涌入 RiskEngine"""

    def __init__(self, risk_engine: RiskEngine, portfolio: Portfolio):
        self._risk_engine = risk_engine
        self._portfolio = portfolio

    def filter(self, signal: SignalEvent) -> bool:
        """返回 True 表示通过，False 表示拦截"""
        if signal.action == "CLOSE":
            return True  # 平仓信号直接放行

        # R0-a: stop_loss 必须存在
        if signal.stop_loss is None:
            return False

        # R0-b: 止损距离合理性 [0.1%, 10%]
        stop_distance = abs(signal.entry_price - signal.stop_loss) / signal.entry_price
        if stop_distance < 0.001 or stop_distance > 0.10:
            return False

        # R0-c: HALTED 状态拦截开仓
        if self._risk_engine.status == "HALTED":
            return False

        # R0-d: 品种仓位快速检查（从 Cache 读取）
        symbol_exposure = self._portfolio.get_symbol_exposure_pct(signal.symbol)
        if symbol_exposure >= 0.30:  # R3 阈值
            return False

        return True
```

**设计理由：** HALTED 状态下策略可能在一分钟内发出几十个信号，全部涌入 RiskEngine 只为了被拒绝。预检在 FilterChain 层零成本截断。

#### R1: 当日亏损熔断

```
触发条件: daily_realized_pnl / account_balance < -5%
动作:     进入 HALTED，拒绝所有开仓信号
恢复:     次日 00:00 UTC 自动重置（当日亏损清零）
```

| 项目 | 说明 |
|------|------|
| 计算 | 使用已实现盈亏，不含浮动盈亏 |
| HALTED 状态 | 计算状态，不持久化。每次收到信号时先检查 |
| HALTED 时允许 | 平仓信号、止损触发、手动/AI 平仓 |
| HALTED 时拒绝 | 所有开仓信号（内部+外部） |
| 示例 | 余额 10,000，当日已实现亏损 -500 → 触发 |

#### R2: 单笔风险上限

```
检查:  position_risk / account_balance <= 2%
       position_risk = qty × |entry_price - stop_loss|
动作:  超限则缩减数量
       max_qty = balance × 2% / |entry_price - stop_loss|
最小值: 缩减后名义价值 < $100 USDT → 拒绝
```

**PositionSizer 计算：**
```
输入:
  balance: Decimal          # 账户余额
  risk_percent: Decimal     # 来自 SignalEvent.risk_percent（策略指定）
  entry_price: Decimal      # 入场价格
  stop_loss: Decimal        # 止损价格
  leverage: int             # 杠杆倍数

计算:
  risk_amount = balance × risk_percent
  price_risk = |entry_price - stop_loss|
  qty = risk_amount / price_risk

R2 检查:
  if qty × price_risk > balance × 0.02:
      qty = balance × 0.02 / price_risk  # 缩减
```

**关键约束：** `risk_percent` 必须在 SignalEvent 中携带，不从配置读取。原因：
- 不同策略有不同风险偏好（趋势策略 2%，网格策略 0.5%）
- 策略可能根据信号置信度动态调整
- RiskEngine 不应"了解"策略逻辑

#### R3: 单品种仓位上限

```
检查:  (current_position + new_qty) × price / account_balance <= 30%
动作:  超限则缩减数量
       max_new_qty = (balance × 30% / price) - current_position
最小值: 缩减后名义价值 < $100 USDT → 拒绝
```

#### R4: 单品种当日亏损

```
检查:  symbol_daily_pnl / account_balance >= -3%
动作:  超限则拒绝该品种开仓（直接拒绝，不缩减）
恢复:  次日 00:00 UTC 自动重置
```

#### R5: 总保证金上限

```
检查:  (used_margin + new_margin) / account_balance <= 80%
       new_margin = qty × price / leverage
动作:  超限则缩减数量
       max_margin_available = balance × 80% - used_margin
       max_new_qty = max_margin_available × leverage / price
最小值: 缩减后名义价值 < $100 USDT → 拒绝
```

#### R6: 同向仓位上限

```
检查:  same_direction_exposure / account_balance <= 50%
       same_direction_exposure = 所有同方向持仓名义价值之和
动作:  超限则缩减数量
假设:  加密货币高度相关，同向视为同一风险
```

#### R7: 最大杠杆限制

```
检查:  position_size × price / margin <= max_leverage (10x)
动作:  超限则拒绝（不自动调整杠杆）
说明:  杠杆设置是策略决策，风控只检查不修改
```

#### R8: 清算距离预警

```
检查:  |current_price - liquidation_price| / current_price >= 20%
动作:  仅发布 WARNING 级别告警，不拒绝交易
数据源: Portfolio 从交易所获取清算价格
```

#### R9: 策略级总持仓上限（新增）

```
检查:  strategy_total_exposure / account_balance <= strategy_max_exposure
       strategy_total_exposure = 该策略所有持仓名义价值之和
       strategy_max_exposure = 策略配置中声明的上限
动作:  超限则拒绝（不缩减）
```

**设计背景：** 网格策略每次入场单独看不违反 R2（单笔 < 2%），但累积 20 层后总敞口可能触发 R3（30%）。问题是在第 16 层时 R3 触发，但前 15 层已建仓，网格处于"半完成"状态。R9 从策略维度整体控制。

**策略配置声明：**
```yaml
strategy:
  name: btc_grid
  type: GRID
  max_exposure: 0.25    # 该策略最大占用账户 25%
  grid_levels: 20

strategy:
  name: eth_trend
  type: TREND
  max_exposure: 0.15    # 趋势策略 15%
```

**RiskEngine 维护策略敞口：**
```python
strategy_exposures = {
    "btc_grid": { "current": Decimal("0.18"), "max": Decimal("0.25") },
    "eth_trend": { "current": Decimal("0.12"), "max": Decimal("0.15") }
}
```

### 2.4 缩减规则叠加

多条缩减规则可能同时触发，结果叠加取最小值：

```
信号请求 qty = 10

R2 检查: 单笔风险超限 → 缩减到 qty = 8
R3 检查: 品种仓位超限 → 缩减到 qty = 6
R5 检查: 保证金超限   → 缩减到 qty = 5
R6 检查: 同向超限     → 缩减到 qty = 5 (不变)

最终 approved_qty = 5
triggered_rules = ["R2", "R3", "R5"]

最小有效值: 5 × price >= $100 → 通过 → REDUCED
```

---

## 三、RiskEngine 详细设计

### 3.1 状态定义

```
INIT → READY ←→ HALTED
```

| 状态 | 说明 | 触发条件 |
|------|------|----------|
| INIT | 初始化中 | 启动时 |
| READY | 正常运行 | 初始化完成 |
| HALTED | 熔断 | R1 触发（当日亏损 > 5%） |

**HALTED 特性：**
- 计算状态，不持久化到 Redis
- 次日 00:00 UTC 自动重置
- HALTED 时：拒绝所有开仓，允许平仓

### 3.2 接口设计

```python
class RiskEngine:
    def __init__(
        self,
        clock: IClock,
        portfolio: Portfolio,      # 直接持有引用，同步查询
        message_bus: MessageBus,
        config: RiskConfig,
    ):
        self._clock = clock
        self._portfolio = portfolio
        self._message_bus = message_bus
        self._config = config
        self._status = "INIT"
        self._strategy_exposures: dict[str, StrategyExposure] = {}

    def check_signal(self, signal: SignalEvent) -> RiskCheckResult:
        """
        主入口：接收信号，执行风控检查

        返回 RiskCheckResult，同时发布 RiskDecisionEvent
        """
        # 平仓直接通过
        if signal.action == "CLOSE":
            return RiskCheckResult(decision="APPROVED", ...)

        # 依次执行规则检查
        result = self._run_checks(signal)

        # 发布决策事件
        self._publish_decision(signal, result)

        return result

    def _run_checks(self, signal: SignalEvent) -> RiskCheckResult:
        """执行全部规则检查"""
        triggered = []
        qty = self._calculate_qty(signal)  # PositionSizer

        # 拒绝规则（R1 → R4 → R7 → R9）
        for rule in [self._check_r1, self._check_r4, self._check_r7, self._check_r9]:
            result = rule(signal, qty)
            if result.rejected:
                return RiskCheckResult(
                    decision="REJECTED",
                    reject_rule=result.rule_id,
                    triggered_rules=[result.rule_id],
                    risk_snapshot=self._take_snapshot(signal),
                )

        # 缩减规则（R2 → R3 → R5 → R6）
        for rule in [self._check_r2, self._check_r3, self._check_r5, self._check_r6]:
            result = rule(signal, qty)
            if result.reduced:
                qty = result.new_qty
                triggered.append(result.rule_id)

        # 最小有效值
        if qty * signal.entry_price < self._config.min_effective_value:
            return RiskCheckResult(
                decision="REJECTED",
                reject_rule="MIN_VALUE",
                triggered_rules=triggered + ["MIN_VALUE"],
                risk_snapshot=self._take_snapshot(signal),
            )

        # 告警规则（R8）
        self._check_r8(signal)

        decision = "REDUCED" if triggered else "APPROVED"
        return RiskCheckResult(
            decision=decision,
            original_qty=signal.requested_qty,
            approved_qty=qty,
            triggered_rules=triggered,
            risk_snapshot=self._take_snapshot(signal),
        )
```

### 3.3 RiskCheckResult 数据结构

```python
@dataclass
class RiskCheckResult:
    decision: str               # "APPROVED" | "REJECTED" | "REDUCED"
    original_qty: Decimal       # 原始请求数量
    approved_qty: Decimal       # 批准数量
    reject_reason: str | None   # 拒绝原因（人类可读）
    reject_rule: str | None     # 主要触发规则 "R1", "R4" 等
    triggered_rules: list[str]  # 所有触发的规则
    risk_snapshot: dict         # 风控指标快照
```

### 3.4 RiskDecisionEvent 设计

```python
@dataclass
class RiskDecisionEvent:
    """风控决策事件 - 由 RiskEngine 发布，Strategy 消费"""

    # 基础标识
    event_id: str
    signal_id: str
    strategy_id: str
    instrument_id: str
    ts_event: int               # IClock 时间
    ts_init: int

    # 决策结果
    decision: str               # "APPROVED" | "REJECTED" | "REDUCED"

    # 拒绝信息
    rejection_reason: str | None
    risk_rule_id: str | None        # 主要触发规则
    triggered_rules: list[str]      # 所有触发的规则

    # 仓位信息
    requested_qty: Decimal | None
    approved_qty: Decimal | None    # REDUCED 时缩减后的数量

    # 风控快照
    risk_snapshot: dict
    # {
    #   "account_balance": 10000.0,
    #   "daily_pnl_pct": -0.048,
    #   "symbol_exposure_pct": 0.32,
    #   "margin_usage_pct": 0.82,
    #   "rule_threshold": 0.05,
    #   "rule_current_value": 0.048
    # }
```

**发布路径：**
```
RiskEngine.check_signal()
    ├─ APPROVED → OrderEvent(APPROVED) → ExecutionEngine
    │             RiskDecisionEvent(APPROVED) → Strategy.on_risk_decision() [可选监听]
    ├─ REJECTED → RiskDecisionEvent(REJECTED) → Strategy.on_risk_decision()
    └─ REDUCED  → OrderEvent(APPROVED, adjusted_qty) → ExecutionEngine
                  RiskDecisionEvent(REDUCED) → Strategy.on_risk_decision()
```

### 3.5 Strategy 回调设计

```python
class Strategy:
    def on_risk_decision(self, event: RiskDecisionEvent) -> None:
        """
        风控决策回调 - 可选覆盖

        限制：此回调中禁止以下操作：
        - 调用 self.submit_signal()（会抛出 RuntimeError）
        - 调用 self.submit_order()
        策略可在下一个 on_bar/on_tick 中根据拒绝信息调整后续信号。
        """
        pass
```

**策略可以做的：**

| 行为 | 说明 |
|------|------|
| 记录日志 | 记录被拒原因，用于策略绩效分析 |
| 更新内部状态 | 标记"该品种当前无法开仓" |
| 调整后续参数 | 下次 on_bar 时降低 risk_pct 或换品种 |
| 进入等待模式 | R1 熔断时停止生成信号直到次日 |

**策略不可以做的：**

| 禁止行为 | 原因 |
|----------|------|
| 在回调中重发信号 | 会导致无限循环，用 RuntimeError 强制阻止 |
| 修改风控参数 | 策略无权放松风控 |
| 直接调用 ExecutionEngine | 绕过风控 |

**防重发机制：**
```python
class SignalEngine:
    def _dispatch_risk_decision(self, event: RiskDecisionEvent):
        self._in_risk_callback = True
        try:
            strategy.on_risk_decision(event)
        finally:
            self._in_risk_callback = False

    def submit_signal(self, signal: SignalEvent):
        if self._in_risk_callback:
            raise RuntimeError(
                "Cannot submit signal inside on_risk_decision callback."
            )
```

### 3.6 Portfolio 查询方式

**方案：直接持有 Portfolio 引用（方案 A）**

```python
class RiskEngine:
    def __init__(self, portfolio: Portfolio, ...):
        self._portfolio = portfolio

    def _check_r1(self, signal, qty):
        daily_pnl = self._portfolio.get_daily_pnl()
        balance = self._portfolio.get_balance()
        if daily_pnl / balance < -self._config.R1_daily_loss_limit:
            self._status = "HALTED"
            return RuleResult(rejected=True, rule_id="R1")
```

**理由：**
- 同一 Trading Node 进程内，直接调用效率最高
- 风控数据必须是最新的，Cache 可能有微秒级延迟
- NautilusTrader 等成熟框架也是类似做法

### 3.7 MessageBus 订阅方式

**方案：枚举注册 + 动态注册**

```python
def init_risk_engine(message_bus, strategies):
    risk_engine = RiskEngine(...)

    # 启动时枚举注册
    for strategy_id in strategies:
        message_bus.register(
            f"events.signal.{strategy_id}",
            risk_engine.on_signal_event
        )

    # 事中监控订阅
    for strategy_id in strategies:
        message_bus.register(
            f"events.order.{strategy_id}",
            risk_engine.on_order_event  # 更新统计
        )
        message_bus.register(
            f"events.position.{strategy_id}",
            risk_engine.on_position_event  # 更新敞口
        )
```

运行时新增策略通过 CommandHandler 触发动态注册。

---

## 四、ProtectionEngine 详细设计

### 4.1 核心原则

**仓位即保护，无保护不持仓。** 系统启动时校验所有活跃持仓是否有止损，发现孤立持仓则记录 CRITICAL 日志。

### 4.2 双层保护机制

```
┌─────────────────────────────────────────────────────────┐
│                    双层止损保护                           │
│                                                         │
│  主保护（交易所端）           备保护（本地端）             │
│  ┌─────────────────┐       ┌─────────────────┐          │
│  │ STOP_MARKET 订单 │       │ 本地价格监控     │          │
│  │ 交易所端执行     │       │ 100ms 检查间隔   │          │
│  │ 断网/宕机仍有效  │       │ 兜底保护         │          │
│  └─────────────────┘       └─────────────────┘          │
│                                                         │
│  触发优先级: 交易所止损 > 本地监控                        │
│  防重复: 一仓一止损，modify = cancel + create            │
└─────────────────────────────────────────────────────────┘
```

**交易所止损（主）：**
- 使用 STOP_MARKET 订单
- 优先 Bracket Order 原子提交（ADR-017）
- 断网/宕机时仍有效

**本地监控（备）：**
- 监控 Cache 中的 last_price
- 触发条件（含容差）：
  - LONG: `last_price <= stop_loss × 1.001`
  - SHORT: `last_price >= stop_loss × 0.999`
- 触发后：检查交易所订单状态 → 未触发则发 MARKET 平仓

**防重复触发：**
- 每个持仓只能有一个活跃止损订单
- 本地监控触发前先查交易所止损状态
- 使用 Protection 实体的 `stop_status` 状态机防重入

### 4.3 止损状态机

```
                    ┌─────────────┐
                    │   PENDING   │ 止损订单提交中
                    └──────┬──────┘
                           │ 交易所确认 (30s 超时)
                           ▼
                    ┌─────────────┐
        ┌──────────│   ACTIVE    │ 止损订单生效
        │          └──────┬──────┘
        │                 │ 价格触发
        │                 ▼
        │          ┌─────────────┐
        │          │  TRIGGERED  │ 止损已执行
        │          └─────────────┘
        │
        │ 提交失败 / 30s 超时
        ▼
  ┌─────────────┐
  │   FAILED    │ → 升级处理
  └─────────────┘
```

### 4.4 止损失败升级处理

```
止损订单提交
    │
    ├─ 成功 → 等待交易所确认
    │           │
    │           ├─ 30s 内确认 → ACTIVE
    │           │
    │           └─ 30s 超时 → 升级处理
    │
    └─ 失败 → 重试 (最多 3 次，间隔 500ms)
                │
                └─ 3 次失败 → 升级处理

升级处理:
  1. 发送 CRITICAL 紧急报警
  2. 启用本地价格监控（备保护激活）
  3. 直接向 ExecutionEngine 发送 MARKET 平仓
  4. 标记人工介入标志

关键: 紧急平仓绕过 RiskEngine（平仓减少风险，无需风控审批）
```

### 4.5 ATR 动态移动止损（ADR-016）

```
trailing_stop:
  enabled: true
  activation_atr: 1.0      # 盈利达到 1.0 ATR 时激活
  trail_step_atr: 0.5      # 每 0.5 ATR 移动一次
  trail_distance_atr: 1.5  # 保持与极值 1.5 ATR 距离
```

**LONG 持仓计算：**
```
新止损 = highest_price - trail_distance_atr × ATR

触发移动条件:
  highest_price - last_highest >= trail_step_atr × ATR
```

**SHORT 持仓计算：**
```
新止损 = lowest_price + trail_distance_atr × ATR

触发移动条件:
  last_lowest - lowest_price >= trail_step_atr × ATR
```

**关键约束：**
- 止损只能向有利方向移动（LONG 只升不降，SHORT 只降不升）
- 激活后不可关闭
- ATR 使用当前最新值
- 移动后通过 ModifyStopEvent → ExecutionEngine 修改交易所订单

### 4.6 Bracket Order 原子入场（ADR-017）

```
ExecutionEngine 提交入场订单时:
    │
    ├─ 交易所支持 Bracket Order → 原子提交
    │   入场 + 止损 + 止盈(可选) 同时提交
    │   入场成交时止损立即生效，零时延
    │   → ProtectionEngine 收到 ProtectionActiveEvent，只需跟踪状态
    │
    └─ 不支持 → 分步提交
        入场成交后再提交止损
        典型时延 < 100ms
        本地监控兜底
        → ProtectionEngine 收到 PositionEvent，创建止损订单
```

### 4.7 仓位变更同步

| 场景 | ProtectionEngine 处理 |
|------|----------------------|
| 部分平仓 | 按比例调整止损订单数量 |
| 加仓 | 重新计算止损（根据策略配置） |
| 全部平仓 | 取消止损订单，清理 Protection |

### 4.8 Protection 数据结构

```python
@dataclass
class Protection:
    position_id: str
    symbol: str
    direction: str              # LONG / SHORT
    quantity: Decimal

    # 止损
    stop_price: Decimal
    stop_order_id: str | None
    stop_status: str            # PENDING / ACTIVE / TRIGGERED / FAILED
    exchange_confirmed: bool

    # 止盈
    take_profit_price: Decimal | None
    take_profit_order_id: str | None

    # 移动止损
    trailing_activated: bool
    extreme_price: Decimal | None    # LONG: 最高价 / SHORT: 最低价
    current_stop: Decimal | None
    last_update_at: int | None

    # 本地监控
    local_monitoring: bool

    # 时间戳
    created_at: int
    updated_at: int
```

### 4.9 滑点保护

**止损执行时的滑点控制：**

| 保护措施 | 说明 |
|----------|------|
| STOP_MARKET 而非 STOP_LIMIT | 优先成交，接受滑点 |
| 最坏价格检测 | 成交价偏离止损价 > 1% 时记录 WARNING |
| 统计止损滑点 | 用于评估交易所执行质量和优化止损距离 |

```python
def _check_stop_slippage(self, fill_price: Decimal, stop_price: Decimal):
    slippage_pct = abs(fill_price - stop_price) / stop_price
    if slippage_pct > 0.01:  # > 1%
        self._log.warning(f"High stop-loss slippage: {slippage_pct:.2%}")
        self._metrics.record_slippage(slippage_pct)
```

---

## 五、风险敞口识别

### 5.1 敞口维度

| 维度 | 计算方式 | 监控频率 |
|------|----------|----------|
| 品种集中度 | 单品种名义价值 / 账户余额 | 每次风控检查 |
| 方向集中度 | 同向持仓名义价值 / 账户余额 | 每次风控检查 |
| 策略集中度 | 策略总持仓 / 账户余额 | 每次风控检查 |
| 保证金使用率 | 已用保证金 / 账户余额 | 每次风控检查 |
| 清算距离 | \|当前价 - 清算价\| / 当前价 | 每次价格更新 |
| 当日已实现盈亏 | 累计已平仓盈亏 / 账户余额 | 每次平仓 |

### 5.2 多品种相关性（简化方案）

加密货币市场中主流币种高度相关。采用简化假设：

```
假设：所有加密货币同向持仓视为同一风险敞口

R6 实现：
  long_exposure = sum(pos.notional for pos in positions if pos.direction == "LONG")
  short_exposure = sum(pos.notional for pos in positions if pos.direction == "SHORT")

  检查: max(long_exposure, short_exposure) / balance <= 50%
```

**未来扩展（v2）：** 引入滚动相关性矩阵，区分高相关组（BTC/ETH）和低相关组（SOL/AVAX），按组计算敞口。

### 5.3 流动性风险

**大单冲击成本估算：**

```python
def estimate_market_impact(qty: Decimal, avg_daily_volume: Decimal) -> Decimal:
    """
    估算大单对市场价格的冲击

    公式: impact = k × sqrt(qty / daily_volume)
    k: 冲击系数，加密货币市场典型值 0.1 ~ 0.5
    """
    participation_rate = qty / avg_daily_volume
    impact = Decimal("0.2") * (participation_rate ** Decimal("0.5"))
    return impact
```

**应用场景：**
- 回测中使用 VolumeAwareFillModel 模拟冲击成本
- 实盘中大单拆分（qty > daily_volume × 1%）

### 5.4 尾部风险（极端行情最大损失）

**Monte Carlo 模拟（回测分析用）：**

```python
def simulate_tail_risk(
    positions: list[Position],
    volatility: Decimal,
    simulations: int = 10000,
    confidence: float = 0.99
) -> Decimal:
    """
    模拟极端行情下的最大损失

    方法: 对当前持仓组合，模拟 N 次价格变动，
          取 99% 分位数作为 VaR

    返回: 99% VaR (最大可能损失)
    """
    losses = []
    for _ in range(simulations):
        total_loss = Decimal("0")
        for pos in positions:
            # 模拟价格变动 (正态分布)
            price_change = random.gauss(0, float(volatility))
            pnl = pos.quantity * pos.entry_price * Decimal(str(price_change))
            if pos.direction == "LONG":
                total_loss += pnl
            else:
                total_loss -= pnl
        losses.append(total_loss)

    losses.sort()
    var_index = int(len(losses) * (1 - confidence))
    return abs(losses[var_index])
```

**应用场景：** AI Agent 消费此指标，作为风控参数调整的参考依据。

---

## 六、风控执行机制

### 6.1 风控检查时序

```
信号生成后（事前）:
  SignalFilterChain → RiskPreFilter(R0) → RiskEngine(R1-R9)

下单前（事前）:
  ExecutionEngine 提交前再次检查订单有效性（价格精度、最小下单量）

成交后（事后）:
  ProtectionEngine 确认止损到位
  RiskEngine 更新敞口指标
  Portfolio 更新持仓和盈亏
```

### 6.2 风控触发后的处置流程

| 触发类型 | 处置流程 |
|----------|---------|
| R1 熔断 | RiskEngine → HALTED → 拒绝所有开仓 → 次日自动恢复 |
| R2/R3/R5/R6 缩减 | 缩减 qty → 检查最小值 → 通过/拒绝 |
| R4/R7/R9 拒绝 | 拒绝信号 → RiskDecisionEvent → 策略处理 |
| R8 预警 | 发 WARNING 告警 → AI/人工关注 |
| 止损失败升级 | CRITICAL 告警 → 本地监控 → MARKET 平仓 → 人工介入 |

### 6.3 风控状态 Redis 持久化

```
# 风控运行状态（StateManager 定时写入）
state:{exchange}.risk = {
    "status": "READY" | "HALTED",
    "halted_since": null | timestamp,
    "daily_stats": {
        "signals_received": 100,
        "orders_approved": 80,
        "orders_rejected": 15,
        "orders_reduced": 5,
        "rejection_by_rule": {
            "R1": 2, "R4": 8, "R7": 5
        }
    }
}

# ProtectionEngine 状态
state:{exchange}.protections = {
    "{position_id}": {
        "stop_status": "ACTIVE",
        "stop_price": "42000.00",
        "trailing_activated": true,
        "extreme_price": "45000.00",
        "local_monitoring": false
    }
}

# 策略敞口
state:{exchange}.strategy_exposures = {
    "btc_grid": { "current_pct": 0.18, "max_pct": 0.25 },
    "eth_trend": { "current_pct": 0.12, "max_pct": 0.15 }
}
```

**跨节点广播：**
```
pub:{exchange}:alert    # 风控告警事件
pub:{exchange}:risk     # 风控状态变更（HALTED/READY）
```

### 6.4 风控日志

**关键日志点：**

| 事件 | 级别 | 内容 |
|------|------|------|
| 信号接收 | INFO | signal_id, symbol, direction, qty |
| 规则触发（缩减） | INFO | rule, original_qty, approved_qty |
| 规则触发（拒绝） | WARNING | rule, reason, risk_snapshot |
| HALTED 触发 | ERROR | daily_loss, threshold |
| HALTED 恢复 | INFO | reset_reason |
| 订单批准 | INFO | order_id, approved_qty |
| 止损建立 | INFO | position_id, stop_price, method(bracket/step) |
| 止损失败 | ERROR | position_id, retry_count, reason |
| 本地止损触发 | WARNING | position_id, trigger_price |
| 无保护持仓 | CRITICAL | position_id, duration |

**结构化日志（供 AI 消费）：**

```json
{
    "type": "RISK_DECISION",
    "timestamp": 1708473600000,
    "signal_id": "sig-abc-123",
    "strategy_id": "btc_grid",
    "symbol": "BTCUSDT",
    "decision": "REDUCED",
    "original_qty": 1.5,
    "approved_qty": 1.2,
    "triggered_rules": ["R3"],
    "risk_snapshot": {
        "daily_pnl_pct": -0.032,
        "symbol_exposure_pct": 0.28,
        "margin_usage_pct": 0.65,
        "R3_headroom": 0.02
    }
}
```

---

## 七、风控参数管理

### 7.1 参数热更新

**通过 Redis 配置同步实现（v7 架构 3.4 节）：**

```
WebAPI (用户修改阈值)
    │
    ├─ SET config:risk → Redis
    ├─ PUBLISH config_change "risk"
    │
    ▼
Trading Node (CommandHandler 收到通知)
    │
    ├─ GET config:risk → 读取新配置
    ├─ RiskEngine.update_config(new_config)
    │
    ▼
RiskEngine 使用新阈值（下次检查生效）
```

**参数验证：**
```python
def update_config(self, new_config: RiskConfig):
    """热更新风控参数（带验证）"""
    # 硬底线验证
    assert new_config.R1_daily_loss_limit >= 0.02, "R1 不能低于 2%"
    assert new_config.R1_daily_loss_limit <= 0.20, "R1 不能高于 20%"
    assert new_config.R7_max_leverage <= 20, "杠杆不能超过 20x"

    self._config = new_config
    self._log.info(f"Risk config updated: {new_config}")
```

### 7.2 市场环境参数预设

```yaml
risk_presets:
  conservative:       # 保守（熊市/高波动）
    R1_daily_loss_limit: 0.03
    R2_single_risk_limit: 0.01
    R3_symbol_position_limit: 0.20
    R5_total_margin_limit: 0.60
    R7_max_leverage: 5

  normal:             # 正常
    R1_daily_loss_limit: 0.05
    R2_single_risk_limit: 0.02
    R3_symbol_position_limit: 0.30
    R5_total_margin_limit: 0.80
    R7_max_leverage: 10

  aggressive:         # 激进（牛市/低波动）
    R1_daily_loss_limit: 0.08
    R2_single_risk_limit: 0.03
    R3_symbol_position_limit: 0.40
    R5_total_margin_limit: 0.85
    R7_max_leverage: 10
```

**切换方式：**
```
POST /cmd/{exchange}/config/update
{
    "type": "RISK_PRESET",
    "preset": "conservative"
}
```

### 7.3 AI 可调参数边界

```yaml
ai_tunable_risk_params:
  R1_daily_loss_limit:
    current: 0.05
    ai_range: [0.02, 0.10]       # AI 可调: 2% ~ 10%
  R2_single_risk_limit:
    current: 0.02
    ai_range: [0.005, 0.03]      # AI 可调: 0.5% ~ 3%
  R3_symbol_position_limit:
    current: 0.30
    ai_range: [0.10, 0.40]       # AI 可调: 10% ~ 40%
  R5_total_margin_limit:
    current: 0.80
    ai_range: [0.50, 0.90]       # AI 可调: 50% ~ 90%
  R6_same_direction_limit:
    current: 0.50
    ai_range: [0.30, 0.60]       # AI 可调: 30% ~ 60%

  # 不可调参数（硬底线）
  R7_max_leverage: 10             # 杠杆上限绝不允许 AI 修改
  min_effective_value: 100        # 最小有效值绝不允许 AI 修改
```

**原则：AI 可以收紧风控，但不可以放松风控超出预设边界。**

---

## 八、AI 可观测性指标

### 8.1 完整指标体系

```
# 通过 events.ai.risk 频道发布
# 每次风控决策后更新

risk_state: {
    # 引擎状态
    engine_status: "READY" | "HALTED",
    halted_since: timestamp | null,

    # 账户级敞口
    total_margin_usage: 0.65,           # R5
    long_exposure_pct: 0.35,            # R6
    short_exposure_pct: 0.15,           # R6
    daily_realized_pnl_pct: -0.032,     # R1

    # 各规则"距触发的余量" (AI 最有价值的指标)
    rule_headroom: {
        R1: 0.018,          # 还有 1.8% 才熔断
        R3_BTCUSDT: 0.12,   # BTC 还有 12% 才触发品种上限
        R3_ETHUSDT: 0.20,   # ETH 还有 20%
        R5: 0.15,           # 保证金还有 15% 余量
        R6_LONG: 0.15       # 多头还有 15% 余量
    },

    # 品种级敞口
    symbol_exposures: {
        "BTCUSDT": { position_pct: 0.18, daily_pnl_pct: -0.01 },
        "ETHUSDT": { position_pct: 0.10, daily_pnl_pct: 0.005 }
    },

    # 策略级敞口
    strategy_exposures: {
        "btc_grid": { current: 0.18, max: 0.25 },
        "eth_trend": { current: 0.12, max: 0.15 }
    },

    # ProtectionEngine 状态
    protection_stats: {
        total_protections: 5,
        active_stops: 4,
        failed_stops: 0,
        local_monitoring_active: 1,
        trailing_activated: 2,
        avg_stop_setup_latency_ms: 120
    }
}

# 每日统计
daily_stats: {
    signals_received: 100,
    approved: 80,
    rejected: 15,
    reduced: 5,
    rejection_by_rule: { R1: 2, R4: 8, R7: 5 },
    avg_check_latency_ms: 0.5,
    stop_loss_failure_rate: 0.0,
    local_trigger_count: 0
}
```

### 8.2 AI 操作的风控路由

| AI 操作类型 | 是否走 RiskEngine | 说明 |
|------------|-------------------|------|
| 开仓 | 必须 | 无豁免，AI 也可能犯错 |
| 平仓 | 绕过 | 平仓减少风险，允许快速通道 |
| 调参 | 不走 RiskEngine，受范围约束 | 硬底线参数不可调 |
| 策略暂停/恢复 | 走 CommandHandler | 运维操作，需审计日志 |
| 紧急全部平仓 | 绕过 | 允许，CRITICAL 级审计日志 |

**AI 操作审计日志：**
```json
{
    "type": "AI_ACTION",
    "action": "ADJUST_RISK_PARAM",
    "param": "R2_single_risk_limit",
    "old_value": 0.02,
    "new_value": 0.015,
    "reason": "Market volatility increased 50% in last 4 hours",
    "ai_confidence": 0.85,
    "timestamp": "2026-02-21T10:30:00Z"
}
```

---

## 九、监控与告警

### 9.1 告警级别

| 级别 | 触发条件 | 通道 |
|------|---------|------|
| INFO | 连接恢复、HALTED 重置、配置更新 | Redis Pub/Sub → WebSocket |
| WARNING | R8 清算距离预警、本地止损触发、止损滑点 > 1% | Redis + Webhook + **Telegram** |
| ERROR | R1 熔断触发、止损失败（已重试）、风控检查延迟 > 10ms | Redis + Webhook + **Telegram** |
| CRITICAL | 无保护持仓、止损升级处理、系统异常 | Redis + Webhook + **Telegram** + 电话 |

### 9.2 监控指标与阈值

| 指标 | 正常范围 | 告警阈值 | 级别 |
|------|---------|----------|------|
| stop_loss_setup_latency_ms | < 500 | > 1000 | ERROR |
| stop_loss_failure_rate | 0% | > 1% | ERROR |
| local_trigger_count | 0 | > 0 | WARNING |
| unprotected_position_count | 0 | > 0 | CRITICAL |
| risk_check_latency_ms | < 1 | > 10 | WARNING |
| daily_rejection_rate | < 30% | > 50% | WARNING |

### 9.3 Telegram 通知触发规则（风控相关）

风控模块通过统一的 `NotificationService` 发布 Telegram 通知。以下定义风控层负责触发的所有 Telegram 消息事件。

**架构位置：** 风控事件 → `pub:{exchange}:alert` (Redis Pub/Sub) → WebAPI → NotificationService → Telegram Bot API

#### 9.3.1 风控规则触发通知

| 触发事件 | Telegram 通知 | 优先级 | 消息模板 |
|----------|--------------|--------|---------|
| R1 熔断触发 | 立即发送 | HIGH | `[HALTED] {exchange} 当日亏损熔断触发 ({daily_pnl_pct}% > {threshold}%)，所有开仓已暂停，次日 00:00 UTC 自动恢复` |
| R1 熔断恢复 | 立即发送 | NORMAL | `[RECOVERED] {exchange} 熔断已恢复，开仓功能已启用` |
| R4 品种亏损拒绝 | 汇总发送(5min) | NORMAL | `[RISK] {symbol} 当日亏损达 {pnl_pct}%，已暂停该品种开仓` |
| R8 清算距离预警 | 立即发送 | HIGH | `[WARNING] {symbol} 清算距离仅 {distance}%，请关注仓位风险` |
| 风控规则缩减 | 不发送 | - | 缩减是正常行为，不需要打扰用户 |
| R7 杠杆拒绝 | 汇总发送(5min) | NORMAL | `[RISK] {symbol} 杠杆 {leverage}x 超限(上限 {max}x)，已拒绝` |

#### 9.3.2 ProtectionEngine 通知

| 触发事件 | Telegram 通知 | 优先级 | 消息模板 |
|----------|--------------|--------|---------|
| 止损失败(3次重试后) | 立即发送 | CRITICAL | `[CRITICAL] {symbol} 止损订单失败! 已启用本地监控并尝试市价平仓，请立即检查` |
| 本地止损触发 | 立即发送 | HIGH | `[STOP] {symbol} 本地止损触发 @ {price}，交易所止损未生效，已发送市价平仓` |
| 无保护持仓发现 | 立即发送 | CRITICAL | `[CRITICAL] {symbol} 发现无保护持仓(持续 {duration}s)! 请立即处理` |
| 止损滑点 > 1% | 延迟发送(1min) | NORMAL | `[SLIPPAGE] {symbol} 止损滑点 {slippage_pct}% (止损价 {stop} / 成交价 {fill})` |

#### 9.3.3 AI 风控操作通知

| 触发事件 | Telegram 通知 | 优先级 | 消息模板 |
|----------|--------------|--------|---------|
| AI 调整风控参数(Level 1 自动) | 立即发送 | NORMAL | `[AI] 自动收紧 {param}: {old} → {new} (原因: {reason})` |
| AI 建议调整参数(Level 2 待审核) | 立即发送 + 审核按钮 | HIGH | `[AI 待审核] 建议调整 {param}: {old} → {new}\n原因: {reason}\n置信度: {confidence}\n/approve_{request_id} 或 /reject_{request_id}` |
| AI 紧急全仓平仓 | 立即发送 | CRITICAL | `[AI EMERGENCY] 触发紧急全仓平仓!\n条件: {trigger_conditions}\n已平仓位: {positions}\n系统进入 1h 冷却期` |
| AI 建议策略暂停(Level 2) | 立即发送 + 审核按钮 | HIGH | `[AI 待审核] 建议暂停策略 {strategy_id}\n原因: {reason}\n/approve_{request_id} 或 /reject_{request_id}` |

#### 9.3.4 人工审核机制（Telegram 交互）

Level 2 操作需要用户通过 Telegram 明确 approve/reject：

```
Telegram 审核流程:

1. AI 发出建议 → NotificationService → Telegram
   消息包含: /approve_{request_id} 和 /reject_{request_id} 命令

2. 用户在 Telegram 中回复:
   /approve_req_abc123    → WebAPI 收到 → CommandHandler 执行
   /reject_req_abc123     → WebAPI 收到 → 通知 AI 建议被拒

3. 超时处理:
   30 分钟无响应 → 自动拒绝（安全优先）
   发送提醒: "[TIMEOUT] AI 建议 {request_id} 已超时自动拒绝"

4. 审核记录:
   所有 approve/reject 写入审计日志，含用户 ID 和时间戳
```

**Telegram Bot 命令列表（风控相关）：**

| 命令 | 说明 |
|------|------|
| `/status` | 查看当前风控状态（READY/HALTED）+ 各规则余量 |
| `/exposure` | 查看当前持仓敞口汇总 |
| `/approve_{id}` | 批准 AI Level 2 操作 |
| `/reject_{id}` | 拒绝 AI Level 2 操作 |
| `/halt {exchange}` | 手动触发熔断（紧急） |
| `/resume {exchange}` | 手动解除熔断 |
| `/cooldown_off` | 解除 AI 紧急平仓后的冷却期 |

#### 9.3.5 通知频率控制（防刷屏）

| 通知类型 | 频率控制 | 说明 |
|----------|---------|------|
| CRITICAL | 无限制，每次都发 | 生命线事件不可抑制 |
| HIGH | 同类事件 5 分钟内最多 3 条 | 防止 R8 预警频繁刷屏 |
| NORMAL | 同类事件汇总，5 分钟一批 | R4/R7 拒绝汇总为一条消息 |
| 持续性事件 | 首次立即发，之后每 15 分钟重复（含持续时长） | 如 HALTED 持续提醒 |

#### 9.3.6 风控事件发布接口

RiskEngine / ProtectionEngine 通过统一接口发布通知事件，不直接调用 Telegram API：

```python
class RiskAlertPublisher:
    """风控告警发布器 - 将告警事件写入 Redis Pub/Sub"""

    def __init__(self, redis_client, exchange: str):
        self._redis = redis_client
        self._exchange = exchange
        self._channel = f"pub:{exchange}:alert"

    def publish_alert(
        self,
        level: str,           # "INFO" | "WARNING" | "ERROR" | "CRITICAL"
        event_type: str,      # "R1_HALTED" | "STOP_FAILED" | "AI_PARAM_CHANGE" ...
        message: str,         # 人类可读消息
        data: dict,           # 结构化数据
        telegram: bool = True,  # 是否推送 Telegram
        requires_approval: bool = False,  # 是否需要人工审核
        approval_request_id: str | None = None,
    ):
        alert = {
            "level": level,
            "event_type": event_type,
            "message": message,
            "data": data,
            "telegram": telegram,
            "requires_approval": requires_approval,
            "approval_request_id": approval_request_id,
            "timestamp": int(time.time() * 1000),
        }
        self._redis.publish(self._channel, json.dumps(alert))
```

WebAPI 订阅 `pub:{exchange}:alert`，根据 `telegram: true` 标志路由到 Telegram NotificationService。

---

## 十、回测与实盘一致性

### 10.1 一致性保证

| 维度 | 回测 | 实盘 | 一致性 |
|------|------|------|--------|
| RiskEngine 代码 | 完全相同 | 完全相同 | 100% |
| 风控规则 | 全部启用（R1-R9） | 全部启用 | 100% |
| 风控参数 | 相同百分比阈值 | 相同 | 100% |
| 时间源 | SimulatedClock | SystemClock | IClock 抽象统一 |
| Portfolio 查询 | 模拟数据 | 真实数据 | 接口相同 |
| ProtectionEngine | SimulatedExchange 执行 | 交易所执行 | 行为差异（延迟） |

### 10.2 已知偏差

| 偏差来源 | 影响 | 缓解措施 |
|----------|------|---------|
| 止损建立延迟 | 回测中瞬间生效，实盘有延迟 | SimulatedExchange 可配置 `simulated_stop_loss_latency_ms` |
| 滑点 | 回测默认最优价成交 | 使用 SlippageFillModel / VolumeAwareFillModel |
| API 限频 | 回测无限频限制 | 不影响风控（限频在 FilterChain） |
| 网络中断 | 回测无中断 | DEGRADED 状态仅影响信号生成，不影响风控规则 |

---

## 十一、配置参考

### 11.1 完整风控配置

```yaml
# config/risk.yaml

risk:
  rules:
    R1_daily_loss_limit: 0.05        # 5% 当日亏损熔断
    R2_single_risk_limit: 0.02       # 2% 单笔风险上限
    R3_symbol_position_limit: 0.30   # 30% 单品种仓位上限
    R4_symbol_daily_loss_limit: 0.03 # 3% 单品种当日亏损
    R5_total_margin_limit: 0.80      # 80% 总保证金上限
    R6_same_direction_limit: 0.50    # 50% 同向仓位上限
    R7_max_leverage: 10              # 10x 最大杠杆
    R8_liquidation_warning: 0.20     # 20% 清算距离预警

  min_effective_value: 100           # $100 USDT 最小有效值
  disabled_rules: []                 # 可禁用规则列表

protection_engine:
  stop_loss_retry_count: 3
  stop_loss_retry_interval_ms: 500
  stop_loss_timeout_seconds: 30
  local_monitoring_tolerance: 0.001  # 本地监控容差
  price_check_interval_ms: 100

trailing_stop:
  default_activation_atr: 1.0
  default_trail_step_atr: 0.5
  default_trail_distance_atr: 1.5

risk_prefilter:
  min_stop_distance_pct: 0.001      # 0.1%
  max_stop_distance_pct: 0.10       # 10%

ai_tunable:
  R1_range: [0.02, 0.10]
  R2_range: [0.005, 0.03]
  R3_range: [0.10, 0.40]
  R5_range: [0.50, 0.90]
  R6_range: [0.30, 0.60]
  immutable: [R7_max_leverage, min_effective_value]
```

---

## 十二、与其他模块的接口契约

| 模块 | 接口 | 方向 | 说明 |
|------|------|------|------|
| SignalEngine | SignalEvent | → RiskEngine | 信号输入 |
| SignalEngine | RiskDecisionEvent | RiskEngine → | 风控决策反馈 |
| ExecutionEngine | OrderEvent(APPROVED) | RiskEngine → | 批准的订单 |
| Portfolio | get_balance/positions/pnl | RiskEngine 查询 | 直接引用调用 |
| ProtectionEngine | PositionEvent | → ProtectionEngine | 持仓变更触发止损管理 |
| ProtectionEngine | StopOrderEvent | → ExecutionEngine | 止损订单请求 |
| StateManager | risk state | RiskEngine → Redis | 状态持久化 |
| AI Agent | events.ai.risk | RiskEngine → | 可观测性指标 |
| CommandHandler | config update | → RiskEngine | 参数热更新 |
| FilterChain | RiskPreFilter | RiskEngine 提供 | 快速预检逻辑 |
