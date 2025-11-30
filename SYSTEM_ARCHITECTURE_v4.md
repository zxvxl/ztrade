# z-trade 系统架构设计 v4.0

> **设计理念**: 六边形架构 + 领域驱动设计 + 事件驱动
>
> **版本**: v4.0
>
> **日期**: 2025-11-30

---

## 目录

- [第一部分：系统本质](#第一部分系统本质)
- [第二部分：领域模型](#第二部分领域模型)
- [第三部分：六边形架构](#第三部分六边形架构)
- [第四部分：端口定义](#第四部分端口定义)
- [第五部分：领域事件](#第五部分领域事件)
- [第六部分：核心服务](#第六部分核心服务)
- [第七部分：应用引擎](#第七部分应用引擎)
- [第八部分：目录结构](#第八部分目录结构)
- [第九部分：业务流程](#第九部分业务流程)

---

# 第一部分：系统本质

## 1.1 量化交易系统的本质

```
一句话: 在正确的时间，以正确的价格，买卖正确数量的资产

分解:
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                          │
│   输入                    处理                      输出                 │
│   ────                    ────                      ────                 │
│                                                                          │
│   市场数据 ─────────→   分析决策 ─────────→   交易指令                  │
│   (What is)              (What to do)             (Do it)               │
│                                                                          │
│   · 价格                  · 方向判断                · 下单                │
│   · 成交量                · 时机选择                · 改单                │
│   · 订单簿                · 仓位计算                · 撤单                │
│   · 账户状态              · 风险评估                                     │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

## 1.2 核心挑战

| 挑战 | 描述 | 应对策略 |
|-----|------|---------|
| **信息不完整** | 市场信息永远是滞后和不完整的 | 多源数据、置信度评估 |
| **时间关键** | 决策和执行都有时效性 | 事件驱动、异步处理 |
| **状态复杂** | 订单/持仓/资金状态随时变化 | 状态机、事件溯源 |
| **外部依赖** | 依赖交易所，网络可能故障 | 适配器隔离、重试机制 |
| **风险累积** | 小错误可能导致大损失 | 多层风控、熔断机制 |

## 1.3 设计原则

```
┌─────────────────────────────────────────────────────────────────────────┐
│                           核心设计原则                                   │
├─────────────────────────────────────────────────────────────────────────┤
│                                                                          │
│  1. 领域驱动 (Domain-Driven)                                            │
│     · 以交易领域模型为核心，技术细节在外围                               │
│     · 业务逻辑与技术实现分离                                            │
│                                                                          │
│  2. 端口适配 (Ports & Adapters)                                         │
│     · 核心不依赖外部，通过端口与外界交互                                 │
│     · 外部系统变化不影响核心逻辑                                         │
│                                                                          │
│  3. 事件驱动 (Event-Driven)                                             │
│     · 组件间通过事件解耦                                                 │
│     · 便于追踪、审计和扩展                                              │
│                                                                          │
│  4. 可插拔 (Pluggable)                                                  │
│     · 分类器/分析器/策略/风控门都可替换                                  │
│     · 开闭原则：对扩展开放，对修改关闭                                   │
│                                                                          │
│  5. 统一模式 (Unified Mode)                                             │
│     · 实盘/模拟/回测使用同一套核心逻辑                                   │
│     · 回测结果与实盘高度一致                                            │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

---

# 第二部分：领域模型

## 2.1 领域模型概览

```
┌─────────────────────────────────────────────────────────────────────────┐
│                           领域模型全景                                   │
├─────────────────────────────────────────────────────────────────────────┤
│                                                                          │
│  ┌─────────────┐      ┌─────────────┐      ┌─────────────┐             │
│  │  市场域      │      │  交易域      │      │  账户域      │             │
│  │  Market     │      │  Trading    │      │  Account    │             │
│  ├─────────────┤      ├─────────────┤      ├─────────────┤             │
│  │ Instrument  │      │ Order       │      │ Account     │             │
│  │ Candle      │─────→│ Position    │←─────│ Balance     │             │
│  │ Ticker      │      │ Trade       │      │ Margin      │             │
│  │ OrderBook   │      │ Fill        │      │             │             │
│  │ MarketState │      │             │      │             │             │
│  └─────────────┘      └─────────────┘      └─────────────┘             │
│         │                    │                    │                     │
│         └────────────────────┼────────────────────┘                     │
│                              │                                          │
│                              ▼                                          │
│                     ┌─────────────┐                                     │
│                     │  策略域      │                                     │
│                     │  Strategy   │                                     │
│                     ├─────────────┤                                     │
│                     │ Signal      │                                     │
│                     │ Decision    │                                     │
│                     │ Analysis    │                                     │
│                     └─────────────┘                                     │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

## 2.2 市场域 (Market Domain)

### 2.2.1 Instrument - 交易标的

```python
@dataclass(frozen=True)
class Instrument:
    """交易标的 - 值对象，不可变"""

    exchange: str           # 交易所: "binance", "okx"
    symbol: str             # 交易对: "BTC/USDT"
    type: InstrumentType    # 类型: SPOT, PERPETUAL, FUTURES

    # 交易规格
    base_asset: str         # 基础资产: "BTC"
    quote_asset: str        # 计价资产: "USDT"
    price_precision: int    # 价格精度: 2 (小数位)
    quantity_precision: int # 数量精度: 6
    min_quantity: Decimal   # 最小数量: 0.001
    min_notional: Decimal   # 最小名义价值: 10 USDT

    # 合约特有
    contract_size: Decimal = Decimal("1")  # 合约乘数
    settle_asset: str = None               # 结算资产

    @property
    def id(self) -> str:
        """唯一标识: binance:BTC/USDT:PERPETUAL"""
        return f"{self.exchange}:{self.symbol}:{self.type.value}"
```

### 2.2.2 MarketData - 市场数据

```python
@dataclass(frozen=True)
class Candle:
    """K线数据 - 值对象"""

    timestamp: datetime     # K线时间
    open: Decimal          # 开盘价
    high: Decimal          # 最高价
    low: Decimal           # 最低价
    close: Decimal         # 收盘价
    volume: Decimal        # 成交量
    quote_volume: Decimal  # 计价货币成交额
    trades: int            # 成交笔数
    is_closed: bool        # 是否已收盘


@dataclass(frozen=True)
class Ticker:
    """实时行情 - 值对象"""

    timestamp: datetime
    bid: Decimal           # 买一价
    ask: Decimal           # 卖一价
    last: Decimal          # 最新价
    volume_24h: Decimal    # 24小时成交量
    change_24h: Decimal    # 24小时涨跌幅


@dataclass(frozen=True)
class OrderBook:
    """订单簿 - 值对象"""

    timestamp: datetime
    bids: List[Tuple[Decimal, Decimal]]  # [(价格, 数量), ...]
    asks: List[Tuple[Decimal, Decimal]]

    @property
    def spread(self) -> Decimal:
        """买卖价差"""
        if self.bids and self.asks:
            return self.asks[0][0] - self.bids[0][0]
        return Decimal("0")

    @property
    def mid_price(self) -> Decimal:
        """中间价"""
        if self.bids and self.asks:
            return (self.asks[0][0] + self.bids[0][0]) / 2
        return Decimal("0")
```

### 2.2.3 MarketState - 市场状态

```python
@dataclass
class MarketState:
    """市场状态 - 我们对市场的认知"""

    # 行情分类 (四象限)
    regime: MarketRegime           # STRONG_TREND, WEAK_TREND, RANGING, CHAOTIC
    regime_confidence: float       # 分类置信度 0.0~1.0

    # 方向判断
    direction: TrendDirection      # BULLISH, BEARISH, NEUTRAL
    direction_confidence: float    # 方向置信度 0.0~1.0

    # 波动性
    volatility: VolatilityLevel    # LOW, MEDIUM, HIGH, EXTREME
    atr: Decimal                   # ATR 值
    atr_percent: Decimal           # ATR 百分比

    # 动能
    momentum: MomentumState        # STRONG_UP, WEAK_UP, NEUTRAL, WEAK_DOWN, STRONG_DOWN
    adx: Decimal                   # ADX 值

    # 时间戳
    updated_at: datetime


class MarketRegime(Enum):
    """行情分类 - 四象限"""
    STRONG_TREND = "strong_trend"  # ADX≥25, ATR%≥1.5%
    WEAK_TREND = "weak_trend"      # ADX≥25, ATR%<1.5%
    RANGING = "ranging"            # ADX<25, ATR%<1.5%
    CHAOTIC = "chaotic"            # ADX<25, ATR%≥1.5%


class TrendDirection(Enum):
    """趋势方向"""
    BULLISH = "bullish"
    BEARISH = "bearish"
    NEUTRAL = "neutral"
```

## 2.3 交易域 (Trading Domain)

### 2.3.1 Order - 订单

```python
@dataclass
class Order:
    """订单 - 实体，有生命周期"""

    # 标识
    id: str                        # 本地唯一ID (UUID)
    client_order_id: str           # 客户端订单ID (发给交易所)
    exchange_order_id: str = None  # 交易所返回ID (可能为空)

    # 基本信息
    instrument: Instrument
    side: OrderSide                # BUY, SELL
    type: OrderType                # MARKET, LIMIT, STOP, STOP_LIMIT
    time_in_force: TimeInForce     # GTC, IOC, FOK

    # 数量和价格
    quantity: Decimal              # 委托数量
    price: Decimal = None          # 委托价格 (LIMIT)
    stop_price: Decimal = None     # 触发价格 (STOP)

    # 状态
    state: OrderState              # 订单状态
    filled_quantity: Decimal = Decimal("0")  # 已成交数量
    avg_fill_price: Decimal = None # 平均成交价

    # 关联
    parent_order_id: str = None    # 父订单ID (OCO)
    linked_orders: List[str] = None  # 关联订单 (止损/止盈)

    # 元数据
    signal_id: str = None          # 触发此订单的信号ID
    strategy: str = None           # 策略名称

    # 时间戳
    created_at: datetime
    updated_at: datetime
    submitted_at: datetime = None
    filled_at: datetime = None

    # 扩展
    metadata: Dict[str, Any] = None


class OrderState(Enum):
    """订单状态"""

    # 本地状态
    PENDING_NEW = "pending_new"       # 待提交

    # 交易所状态
    SUBMITTED = "submitted"           # 已提交，等待确认
    ACCEPTED = "accepted"             # 已接受，挂单中
    PARTIALLY_FILLED = "partial"      # 部分成交
    FILLED = "filled"                 # 完全成交

    # 取消状态
    PENDING_CANCEL = "pending_cancel" # 取消中
    CANCELLED = "cancelled"           # 已取消

    # 异常状态
    REJECTED = "rejected"             # 被拒绝
    EXPIRED = "expired"               # 已过期
    FAILED = "failed"                 # 失败

    def is_active(self) -> bool:
        """是否活跃订单"""
        return self in (
            OrderState.SUBMITTED,
            OrderState.ACCEPTED,
            OrderState.PARTIALLY_FILLED,
            OrderState.PENDING_CANCEL
        )

    def is_final(self) -> bool:
        """是否终态"""
        return self in (
            OrderState.FILLED,
            OrderState.CANCELLED,
            OrderState.REJECTED,
            OrderState.EXPIRED,
            OrderState.FAILED
        )
```

### 2.3.2 Position - 持仓

```python
@dataclass
class Position:
    """持仓 - 实体，有生命周期"""

    # 标识
    id: str
    instrument: Instrument

    # 方向和数量
    side: PositionSide             # LONG, SHORT, FLAT
    quantity: Decimal              # 持仓数量 (绝对值)

    # 价格
    entry_price: Decimal           # 开仓均价
    current_price: Decimal         # 当前价格
    liquidation_price: Decimal = None  # 强平价格

    # 盈亏
    unrealized_pnl: Decimal        # 未实现盈亏
    realized_pnl: Decimal          # 已实现盈亏 (部分平仓累计)

    # 保证金
    margin: Decimal                # 占用保证金
    leverage: int                  # 杠杆倍数

    # 关联订单
    entry_order_ids: List[str]     # 入场订单
    stop_loss_order_id: str = None # 止损单
    take_profit_order_id: str = None  # 止盈单

    # 状态
    state: PositionState

    # 策略信息
    signal_id: str = None          # 原始信号ID
    strategy: str = None           # 策略名称

    # 时间戳
    opened_at: datetime
    updated_at: datetime
    closed_at: datetime = None

    # 扩展
    metadata: Dict[str, Any] = None

    @property
    def is_open(self) -> bool:
        return self.side != PositionSide.FLAT and self.quantity > 0

    @property
    def notional_value(self) -> Decimal:
        """名义价值"""
        return self.quantity * self.current_price

    @property
    def pnl_percent(self) -> Decimal:
        """盈亏百分比"""
        if self.entry_price == 0:
            return Decimal("0")
        if self.side == PositionSide.LONG:
            return (self.current_price - self.entry_price) / self.entry_price
        else:
            return (self.entry_price - self.current_price) / self.entry_price

    @property
    def r_multiple(self) -> Decimal:
        """R倍数 (需要止损价计算)"""
        # R = 当前盈亏 / 初始风险
        pass


class PositionSide(Enum):
    """持仓方向"""
    LONG = "long"
    SHORT = "short"
    FLAT = "flat"  # 无持仓


class PositionState(Enum):
    """持仓状态"""
    PENDING_OPEN = "pending_open"    # 开仓中
    OPEN = "open"                    # 已开仓
    PENDING_CLOSE = "pending_close"  # 平仓中
    CLOSED = "closed"                # 已平仓
```

### 2.3.3 Trade & Fill - 成交

```python
@dataclass(frozen=True)
class Fill:
    """单次成交 - 值对象"""

    id: str                        # 成交ID
    order_id: str                  # 订单ID
    instrument: Instrument

    side: OrderSide                # 买卖方向
    price: Decimal                 # 成交价
    quantity: Decimal              # 成交量

    fee: Decimal                   # 手续费
    fee_asset: str                 # 手续费资产

    liquidity: Liquidity           # MAKER, TAKER
    timestamp: datetime


@dataclass
class Trade:
    """完整交易 - 实体 (从开仓到平仓)"""

    id: str
    instrument: Instrument
    strategy: str

    # 方向
    side: PositionSide             # LONG, SHORT

    # 入场
    entry_time: datetime
    entry_price: Decimal
    entry_quantity: Decimal
    entry_order_id: str
    entry_reason: str              # 入场原因

    # 出场
    exit_time: datetime = None
    exit_price: Decimal = None
    exit_quantity: Decimal = None
    exit_order_id: str = None
    exit_reason: str = None        # 出场原因: STOP_LOSS, TAKE_PROFIT, SIGNAL, MANUAL

    # 盈亏
    gross_pnl: Decimal = None      # 毛盈亏
    fees: Decimal = None           # 总手续费
    net_pnl: Decimal = None        # 净盈亏
    pnl_percent: Decimal = None    # 盈亏百分比
    r_multiple: Decimal = None     # R倍数

    # 持仓时长
    holding_duration: timedelta = None
    holding_bars: int = None       # 持仓K线数

    # MAE/MFE
    max_adverse_excursion: Decimal = None   # 最大不利偏移
    max_favorable_excursion: Decimal = None # 最大有利偏移
```

## 2.4 账户域 (Account Domain)

```python
@dataclass
class Account:
    """账户 - 实体"""

    exchange: str                  # 交易所
    account_type: str              # SPOT, FUTURES, MARGIN

    # 余额
    balances: Dict[str, Balance]   # {asset: Balance}

    # 权益
    total_equity: Decimal          # 总权益
    available_balance: Decimal     # 可用余额

    # 保证金 (合约)
    total_margin: Decimal          # 总保证金
    used_margin: Decimal           # 已用保证金
    free_margin: Decimal           # 可用保证金
    margin_ratio: Decimal          # 保证金率

    # 持仓
    positions: Dict[str, Position] # {instrument_id: Position}

    # 时间戳
    updated_at: datetime


@dataclass
class Balance:
    """余额 - 值对象"""

    asset: str                     # 资产: "USDT"
    free: Decimal                  # 可用
    locked: Decimal                # 冻结 (挂单占用)

    @property
    def total(self) -> Decimal:
        return self.free + self.locked
```

## 2.5 策略域 (Strategy Domain)

### 2.5.1 Signal - 交易信号

```python
@dataclass
class Signal:
    """交易信号 - 策略的输出"""

    id: str                        # 信号ID
    instrument: Instrument
    strategy: str                  # 策略名称

    # 方向
    direction: SignalDirection     # LONG, SHORT, CLOSE_LONG, CLOSE_SHORT

    # 价格
    entry_price: Decimal           # 建议入场价
    stop_loss: Decimal             # 止损价
    take_profit: Decimal = None    # 止盈价 (可选)

    # 强度
    confidence: float              # 置信度 0.0~1.0
    size_hint: float               # 建议仓位系数 0.0~1.0

    # 来源
    timeframe: str                 # 主时间周期
    reason: str                    # 信号原因
    analysis_snapshot: Dict        # 分析快照

    # 有效性
    valid_until: datetime          # 有效期

    # 时间戳
    generated_at: datetime

    @property
    def is_entry(self) -> bool:
        return self.direction in (SignalDirection.LONG, SignalDirection.SHORT)

    @property
    def is_exit(self) -> bool:
        return self.direction in (SignalDirection.CLOSE_LONG, SignalDirection.CLOSE_SHORT)

    @property
    def risk_reward_ratio(self) -> Decimal:
        """盈亏比"""
        if self.take_profit and self.stop_loss:
            reward = abs(self.take_profit - self.entry_price)
            risk = abs(self.entry_price - self.stop_loss)
            return reward / risk if risk > 0 else Decimal("0")
        return Decimal("0")


class SignalDirection(Enum):
    """信号方向"""
    LONG = "long"              # 做多
    SHORT = "short"            # 做空
    CLOSE_LONG = "close_long"  # 平多
    CLOSE_SHORT = "close_short"# 平空
```

### 2.5.2 Decision - 交易决策

```python
@dataclass
class Decision:
    """交易决策 - 经过风控后的最终决策"""

    id: str
    signal: Signal                 # 原始信号

    # 决策结果
    approved: bool                 # 是否批准

    # 批准时的调整
    actual_size: Decimal = None    # 实际仓位大小
    actual_leverage: int = None    # 实际杠杆

    # 拒绝时的原因
    rejection_reason: str = None
    rejection_gate: str = None     # 哪个风控门拒绝

    # 风控调整记录
    adjustments: List[Dict] = None # [{gate, original, adjusted, reason}]

    # 时间戳
    decided_at: datetime

    @classmethod
    def approve(cls, signal: Signal, size: Decimal,
                adjustments: List[Dict] = None) -> "Decision":
        return cls(
            id=str(uuid4()),
            signal=signal,
            approved=True,
            actual_size=size,
            adjustments=adjustments,
            decided_at=datetime.utcnow()
        )

    @classmethod
    def reject(cls, signal: Signal, reason: str, gate: str = None) -> "Decision":
        return cls(
            id=str(uuid4()),
            signal=signal,
            approved=False,
            rejection_reason=reason,
            rejection_gate=gate,
            decided_at=datetime.utcnow()
        )
```

### 2.5.3 Analysis - 分析结果

```python
@dataclass
class Analysis:
    """分析结果 - 对市场的综合认知"""

    instrument: Instrument
    timestamp: datetime

    # 行情分类结果
    market_state: MarketState

    # 结构分析结果
    structure: StructureAnalysis

    # 段落状态
    segment: SegmentState

    # 反逻辑A状态
    anti_logic: AntiLogicState

    # 多周期分析
    mtf_analysis: Dict[str, TimeframeAnalysis]  # {timeframe: analysis}

    # 上下文快照 (用于回溯)
    context_snapshot: Dict


@dataclass
class StructureAnalysis:
    """结构分析结果"""

    pivots: List[Pivot]            # 拐点序列
    waves: List[Wave]              # 波段序列
    current_extreme: Pivot         # 当前极值点

    path_clarity: Decimal          # 轨迹清晰度
    wave_overlap: Decimal          # 波段重叠度


@dataclass
class SegmentState:
    """段落状态"""

    current_segment: SegmentType   # A, B, C, ANTI_LOGIC_A
    segment_start: datetime
    segment_bars: int
    segment_amplitude: Decimal     # ATR 倍数

    confirmation_status: str       # CONFIRMED, PENDING, NONE


@dataclass
class AntiLogicState:
    """反逻辑A状态"""

    detected: bool
    direction: TrendDirection      # 反逻辑方向
    confidence: float              # 置信度

    trigger_conditions: List[str]  # 触发的条件
    extreme_point: Pivot           # 相关极值点
```

---

# 第三部分：六边形架构

## 3.1 架构全景图

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                                                                                  │
│                        z-trade 六边形架构                                         │
│                        (Hexagonal Architecture)                                  │
│                                                                                  │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│                                                                                  │
│        ┌─────────────────────────────────────────────────────────────┐          │
│        │                     DRIVING ADAPTERS                        │          │
│        │                     (驱动适配器 - 输入)                      │          │
│        │  ┌─────────┐  ┌─────────┐  ┌─────────┐  ┌─────────┐       │          │
│        │  │  Clock  │  │WebSocket│  │REST API │  │   CLI   │       │          │
│        │  │ Adapter │  │ Adapter │  │ Adapter │  │ Adapter │       │          │
│        │  └────┬────┘  └────┬────┘  └────┬────┘  └────┬────┘       │          │
│        └───────┼────────────┼───────────┼────────────┼──────────────┘          │
│                │            │           │            │                          │
│                ▼            ▼           ▼            ▼                          │
│        ┌─────────────────────────────────────────────────────────────┐          │
│        │                      INPUT PORTS                            │          │
│        │                      (输入端口)                              │          │
│        │  ┌──────────────┐ ┌──────────────┐ ┌──────────────┐        │          │
│        │  │IMarketDataPort│ │ICommandPort  │ │ITimePort     │        │          │
│        │  └──────────────┘ └──────────────┘ └──────────────┘        │          │
│        └─────────────────────────┬───────────────────────────────────┘          │
│                                  │                                              │
│                                  ▼                                              │
│  ┌───────────────────────────────────────────────────────────────────────────┐  │
│  │                                                                            │  │
│  │                         APPLICATION CORE                                   │  │
│  │                         (应用核心 - 纯业务逻辑)                             │  │
│  │                                                                            │  │
│  │   ┌────────────────────────────────────────────────────────────────────┐  │  │
│  │   │                      Application Services                          │  │  │
│  │   │  TradingEngine | BacktestEngine | PaperEngine | OptimizeEngine    │  │  │
│  │   └──────────────────────────────┬─────────────────────────────────────┘  │  │
│  │                                  │                                        │  │
│  │   ┌──────────────────────────────┴─────────────────────────────────────┐  │  │
│  │   │                      Domain Services                               │  │  │
│  │   │  AnalysisService | StrategyService | RiskService | ExecutionService│  │  │
│  │   └──────────────────────────────┬─────────────────────────────────────┘  │  │
│  │                                  │                                        │  │
│  │   ┌──────────────────────────────┴─────────────────────────────────────┐  │  │
│  │   │                      Domain Model                                   │  │  │
│  │   │   Instrument | Order | Position | Trade | Account | Signal         │  │  │
│  │   └──────────────────────────────┬─────────────────────────────────────┘  │  │
│  │                                  │                                        │  │
│  │   ┌──────────────────────────────┴─────────────────────────────────────┐  │  │
│  │   │                      Domain Events                                  │  │  │
│  │   │   CandleReceived | SignalGenerated | OrderFilled | ...             │  │  │
│  │   └─────────────────────────────────────────────────────────────────────┘  │  │
│  │                                                                            │  │
│  └────────────────────────────────────────────────────────────────────────────┘  │
│                                  │                                              │
│                                  ▼                                              │
│        ┌─────────────────────────────────────────────────────────────┐          │
│        │                      OUTPUT PORTS                           │          │
│        │                      (输出端口)                              │          │
│        │  ┌──────────────┐ ┌──────────────┐ ┌──────────────┐        │          │
│        │  │IBrokerPort   │ │IStoragePort  │ │INotifyPort   │        │          │
│        │  └──────────────┘ └──────────────┘ └──────────────┘        │          │
│        └───────────────────────────┬─────────────────────────────────┘          │
│                │            │           │            │                          │
│                ▼            ▼           ▼            ▼                          │
│        ┌─────────────────────────────────────────────────────────────┐          │
│        │                     DRIVEN ADAPTERS                         │          │
│        │                     (被驱动适配器 - 输出)                    │          │
│        │  ┌─────────┐  ┌─────────┐  ┌─────────┐  ┌─────────┐       │          │
│        │  │ Binance │  │  OKX    │  │ SQLite  │  │Telegram │       │          │
│        │  │ Adapter │  │ Adapter │  │ Adapter │  │ Adapter │       │          │
│        │  └─────────┘  └─────────┘  └─────────┘  └─────────┘       │          │
│        └─────────────────────────────────────────────────────────────┘          │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

## 3.2 层次职责

| 层次 | 职责 | 特点 |
|-----|------|------|
| **Driving Adapters** | 将外部输入转换为端口调用 | 依赖 Input Ports |
| **Input Ports** | 定义核心如何被调用 | 接口，核心拥有 |
| **Application Services** | 编排领域服务完成用例 | 无业务逻辑 |
| **Domain Services** | 封装业务逻辑 | 核心业务 |
| **Domain Model** | 表达业务概念 | 实体和值对象 |
| **Domain Events** | 表达业务事件 | 解耦组件 |
| **Output Ports** | 定义核心如何调用外部 | 接口，核心拥有 |
| **Driven Adapters** | 实现输出端口 | 实现 Output Ports |

## 3.3 依赖规则

```
┌─────────────────────────────────────────────────────────────────────────┐
│                           依赖方向规则                                   │
├─────────────────────────────────────────────────────────────────────────┤
│                                                                          │
│   依赖方向: 外层 → 内层                                                  │
│                                                                          │
│   ┌─────────────┐                                                       │
│   │  Adapters   │ ────────────────────┐                                 │
│   └─────────────┘                     │                                 │
│          │                            │                                 │
│          │ 依赖                        │ 依赖                            │
│          ▼                            ▼                                 │
│   ┌─────────────┐              ┌─────────────┐                          │
│   │   Ports     │ ◄─────────── │Application  │                          │
│   │ (Interfaces)│   实现       │  Services   │                          │
│   └─────────────┘              └─────────────┘                          │
│          ▲                            │                                 │
│          │                            │ 依赖                            │
│          │ 定义                        ▼                                 │
│   ┌─────────────────────────────────────────┐                          │
│   │              Domain Core                │                          │
│   │     Services | Model | Events           │                          │
│   └─────────────────────────────────────────┘                          │
│                                                                          │
│   规则:                                                                  │
│   1. 核心不知道外部存在                                                  │
│   2. 核心定义端口接口                                                    │
│   3. 适配器实现端口接口                                                  │
│   4. 应用服务编排领域服务                                                │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

---

# 第四部分：端口定义

## 4.1 输入端口 (Input Ports)

### 4.1.1 IMarketDataPort - 市场数据输入

```python
from abc import ABC, abstractmethod
from typing import List


class IMarketDataPort(ABC):
    """市场数据输入端口 - 外部数据如何进入系统"""

    @abstractmethod
    def on_candle(self, instrument: Instrument, timeframe: str,
                  candle: Candle) -> None:
        """
        K线数据到达

        触发时机: 每根K线收盘时
        处理流程: 更新缓存 → 分析 → 策略评估 → 风控 → 执行
        """
        pass

    @abstractmethod
    def on_candles(self, instrument: Instrument, timeframe: str,
                   candles: List[Candle]) -> None:
        """
        批量K线数据 (历史数据填充)

        触发时机: 启动时拉取历史数据
        处理流程: 填充缓存 → 初始化分析状态
        """
        pass

    @abstractmethod
    def on_ticker(self, instrument: Instrument, ticker: Ticker) -> None:
        """
        实时行情更新

        触发时机: 价格变动时 (高频)
        处理流程: 更新价格 → 计算盈亏 → 检查止损
        """
        pass

    @abstractmethod
    def on_orderbook(self, instrument: Instrument, orderbook: OrderBook) -> None:
        """
        订单簿更新

        触发时机: 订单簿变动时
        处理流程: 更新深度数据 → 流动性检查
        """
        pass
```

### 4.1.2 IAccountDataPort - 账户数据输入

```python
class IAccountDataPort(ABC):
    """账户数据输入端口 - 账户变动如何进入系统"""

    @abstractmethod
    def on_balance_update(self, exchange: str, balance: Balance) -> None:
        """
        余额更新

        触发时机: 充提/成交导致余额变化
        处理流程: 更新账户状态 → 检查保证金
        """
        pass

    @abstractmethod
    def on_position_update(self, exchange: str, position: Position) -> None:
        """
        持仓更新 (来自交易所推送)

        触发时机: 持仓变化时
        处理流程: 对账 → 更新本地状态 → 检查止损单
        """
        pass

    @abstractmethod
    def on_order_update(self, exchange: str, order_update: OrderUpdate) -> None:
        """
        订单状态更新

        触发时机: 订单状态变化时 (成交/取消/拒绝)
        处理流程: 更新订单状态 → 更新持仓 → 发布事件
        """
        pass

    @abstractmethod
    def on_trade(self, exchange: str, trade: Fill) -> None:
        """
        成交回报

        触发时机: 订单成交时
        处理流程: 记录成交 → 更新订单 → 更新持仓
        """
        pass
```

### 4.1.3 ICommandPort - 命令输入

```python
class ICommandPort(ABC):
    """命令输入端口 - 人工/API如何控制系统"""

    # ===== 系统控制 =====

    @abstractmethod
    def start(self) -> Result:
        """启动系统"""
        pass

    @abstractmethod
    def stop(self, reason: str = None) -> Result:
        """停止系统"""
        pass

    @abstractmethod
    def pause(self, reason: str = None) -> Result:
        """暂停交易 (保持监控)"""
        pass

    @abstractmethod
    def resume(self) -> Result:
        """恢复交易"""
        pass

    # ===== 紧急操作 =====

    @abstractmethod
    def emergency_close_all(self) -> Result:
        """紧急全平"""
        pass

    @abstractmethod
    def emergency_close_position(self, instrument: Instrument) -> Result:
        """紧急平仓指定品种"""
        pass

    @abstractmethod
    def cancel_all_orders(self, instrument: Instrument = None) -> Result:
        """取消所有订单"""
        pass

    # ===== 配置更新 =====

    @abstractmethod
    def update_config(self, config: Dict[str, Any]) -> Result:
        """更新配置 (热更新)"""
        pass

    @abstractmethod
    def enable_instrument(self, instrument: Instrument) -> Result:
        """启用品种"""
        pass

    @abstractmethod
    def disable_instrument(self, instrument: Instrument) -> Result:
        """禁用品种"""
        pass

    # ===== 查询 =====

    @abstractmethod
    def get_status(self) -> SystemStatus:
        """获取系统状态"""
        pass

    @abstractmethod
    def get_positions(self) -> List[Position]:
        """获取所有持仓"""
        pass

    @abstractmethod
    def get_orders(self, active_only: bool = True) -> List[Order]:
        """获取订单"""
        pass
```

### 4.1.4 ITimePort - 时间驱动

```python
class ITimePort(ABC):
    """时间驱动端口 - 时间如何驱动系统"""

    @abstractmethod
    def on_tick(self, timestamp: datetime) -> None:
        """
        时钟tick

        触发时机: 每秒 (可配置)
        处理流程: 心跳 → 超时检查 → 定时任务
        """
        pass

    @abstractmethod
    def on_interval(self, interval: str, timestamp: datetime) -> None:
        """
        定时间隔

        interval: "1m", "5m", "1h" 等
        处理流程: 定期对账 → 健康检查 → 报告生成
        """
        pass
```

## 4.2 输出端口 (Output Ports)

### 4.2.1 IBrokerPort - 交易执行

```python
class IBrokerPort(ABC):
    """交易执行端口 - 系统如何执行交易"""

    # ===== 订单操作 =====

    @abstractmethod
    async def submit_order(self, order: Order) -> OrderResult:
        """
        提交订单

        返回: OrderResult(success, exchange_order_id, error)

        实现要点:
        - 提交前验证订单参数
        - 处理网络超时和重试
        - 返回交易所订单ID
        """
        pass

    @abstractmethod
    async def cancel_order(self, order_id: str) -> CancelResult:
        """
        取消订单

        返回: CancelResult(success, error)

        实现要点:
        - 处理"已成交无法取消"的情况
        - 处理"订单不存在"的情况
        """
        pass

    @abstractmethod
    async def modify_order(self, order_id: str,
                           changes: OrderModification) -> ModifyResult:
        """
        修改订单 (改价/改量)

        实现要点:
        - 部分交易所不支持，需要撤单重挂
        """
        pass

    # ===== 查询操作 =====

    @abstractmethod
    async def get_order(self, order_id: str) -> Optional[Order]:
        """查询订单状态"""
        pass

    @abstractmethod
    async def get_open_orders(self, instrument: Instrument = None) -> List[Order]:
        """查询活跃订单"""
        pass

    @abstractmethod
    async def get_position(self, instrument: Instrument) -> Optional[Position]:
        """查询持仓"""
        pass

    @abstractmethod
    async def get_positions(self) -> List[Position]:
        """查询所有持仓"""
        pass

    @abstractmethod
    async def get_balance(self) -> Dict[str, Balance]:
        """查询余额"""
        pass

    @abstractmethod
    async def get_account(self) -> Account:
        """查询账户信息"""
        pass

    # ===== 连接状态 =====

    @abstractmethod
    def is_connected(self) -> bool:
        """是否已连接"""
        pass

    @abstractmethod
    def get_latency(self) -> timedelta:
        """获取延迟"""
        pass
```

### 4.2.2 IMarketDataSourcePort - 市场数据源

```python
class IMarketDataSourcePort(ABC):
    """市场数据源端口 - 系统如何获取市场数据"""

    @abstractmethod
    async def subscribe(self, instrument: Instrument,
                        data_types: List[DataType]) -> None:
        """
        订阅数据

        data_types: [CANDLE, TICKER, ORDERBOOK, TRADE]
        """
        pass

    @abstractmethod
    async def unsubscribe(self, instrument: Instrument,
                          data_types: List[DataType] = None) -> None:
        """取消订阅"""
        pass

    @abstractmethod
    async def get_candles(self, instrument: Instrument, timeframe: str,
                          limit: int = 500,
                          start: datetime = None,
                          end: datetime = None) -> List[Candle]:
        """获取历史K线"""
        pass

    @abstractmethod
    async def get_ticker(self, instrument: Instrument) -> Ticker:
        """获取最新行情"""
        pass

    @abstractmethod
    async def get_orderbook(self, instrument: Instrument,
                            depth: int = 20) -> OrderBook:
        """获取订单簿"""
        pass
```

### 4.2.3 IStoragePort - 数据存储

```python
class IStoragePort(ABC):
    """数据存储端口 - 系统如何持久化数据"""

    # ===== 状态持久化 =====

    @abstractmethod
    async def save_state(self, key: str, state: Any) -> None:
        """保存状态"""
        pass

    @abstractmethod
    async def load_state(self, key: str) -> Optional[Any]:
        """加载状态"""
        pass

    @abstractmethod
    async def delete_state(self, key: str) -> None:
        """删除状态"""
        pass

    # ===== 订单存储 =====

    @abstractmethod
    async def save_order(self, order: Order) -> None:
        """保存订单"""
        pass

    @abstractmethod
    async def get_order(self, order_id: str) -> Optional[Order]:
        """获取订单"""
        pass

    @abstractmethod
    async def get_orders(self, filter: OrderFilter) -> List[Order]:
        """查询订单列表"""
        pass

    @abstractmethod
    async def update_order(self, order: Order) -> None:
        """更新订单"""
        pass

    # ===== 持仓存储 =====

    @abstractmethod
    async def save_position(self, position: Position) -> None:
        """保存持仓"""
        pass

    @abstractmethod
    async def get_position(self, instrument_id: str) -> Optional[Position]:
        """获取持仓"""
        pass

    @abstractmethod
    async def get_positions(self, open_only: bool = True) -> List[Position]:
        """获取持仓列表"""
        pass

    # ===== 交易记录 =====

    @abstractmethod
    async def save_trade(self, trade: Trade) -> None:
        """保存交易记录"""
        pass

    @abstractmethod
    async def get_trades(self, filter: TradeFilter) -> List[Trade]:
        """查询交易记录"""
        pass

    # ===== K线存储 =====

    @abstractmethod
    async def save_candles(self, instrument: Instrument, timeframe: str,
                           candles: List[Candle]) -> None:
        """保存K线数据"""
        pass

    @abstractmethod
    async def get_candles(self, instrument: Instrument, timeframe: str,
                          start: datetime, end: datetime) -> List[Candle]:
        """获取K线数据"""
        pass
```

### 4.2.4 INotificationPort - 通知告警

```python
class INotificationPort(ABC):
    """通知告警端口 - 系统如何发送通知"""

    @abstractmethod
    async def notify(self, level: NotificationLevel,
                     title: str, message: str,
                     data: Dict = None) -> None:
        """
        发送通知

        level: INFO, WARNING, ERROR, CRITICAL
        """
        pass

    @abstractmethod
    async def alert(self, alert: Alert) -> None:
        """
        发送告警

        告警会根据级别选择通知渠道
        """
        pass

    @abstractmethod
    async def send_daily_report(self, report: DailyReport) -> None:
        """发送日报"""
        pass

    @abstractmethod
    async def send_trade_notification(self, trade: Trade) -> None:
        """发送交易通知"""
        pass


class NotificationLevel(Enum):
    INFO = "info"          # 仅日志
    WARNING = "warning"    # Webhook
    ERROR = "error"        # Webhook + 邮件
    CRITICAL = "critical"  # Webhook + 邮件 + 短信
```

### 4.2.5 IEventBusPort - 事件总线

```python
class IEventBusPort(ABC):
    """事件总线端口 - 组件间如何通信"""

    @abstractmethod
    def publish(self, event: DomainEvent) -> None:
        """
        发布事件

        同步发布，异步处理
        """
        pass

    @abstractmethod
    def subscribe(self, event_type: Type[DomainEvent],
                  handler: Callable[[DomainEvent], None]) -> None:
        """订阅事件"""
        pass

    @abstractmethod
    def unsubscribe(self, event_type: Type[DomainEvent],
                    handler: Callable[[DomainEvent], None]) -> None:
        """取消订阅"""
        pass

    @abstractmethod
    def subscribe_all(self, handler: Callable[[DomainEvent], None]) -> None:
        """订阅所有事件 (用于日志/审计)"""
        pass
```

---

# 第五部分：领域事件

## 5.1 事件基类

```python
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, Any
from uuid import uuid4


@dataclass(frozen=True)
class DomainEvent:
    """领域事件基类 - 不可变"""

    event_id: str = field(default_factory=lambda: str(uuid4()))
    timestamp: datetime = field(default_factory=datetime.utcnow)

    # 追踪信息
    correlation_id: str = None    # 关联ID (同一业务流程)
    causation_id: str = None      # 因果ID (哪个事件导致)
    source: str = None            # 来源组件

    # 扩展
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def event_type(self) -> str:
        return self.__class__.__name__
```

## 5.2 市场数据事件

```python
@dataclass(frozen=True)
class CandleClosed(DomainEvent):
    """K线收盘事件"""
    instrument: Instrument
    timeframe: str
    candle: Candle


@dataclass(frozen=True)
class TickerUpdated(DomainEvent):
    """行情更新事件"""
    instrument: Instrument
    ticker: Ticker


@dataclass(frozen=True)
class OrderBookUpdated(DomainEvent):
    """订单簿更新事件"""
    instrument: Instrument
    orderbook: OrderBook
```

## 5.3 分析事件

```python
@dataclass(frozen=True)
class MarketAnalyzed(DomainEvent):
    """市场分析完成事件"""
    instrument: Instrument
    analysis: Analysis


@dataclass(frozen=True)
class MarketRegimeChanged(DomainEvent):
    """行情类型变化事件"""
    instrument: Instrument
    old_regime: MarketRegime
    new_regime: MarketRegime


@dataclass(frozen=True)
class SegmentChanged(DomainEvent):
    """段落变化事件"""
    instrument: Instrument
    old_segment: SegmentType
    new_segment: SegmentType


@dataclass(frozen=True)
class AntiLogicDetected(DomainEvent):
    """反逻辑A检测事件"""
    instrument: Instrument
    direction: TrendDirection
    confidence: float
    conditions: List[str]
```

## 5.4 信号事件

```python
@dataclass(frozen=True)
class SignalGenerated(DomainEvent):
    """信号生成事件"""
    instrument: Instrument
    signal: Signal


@dataclass(frozen=True)
class SignalApproved(DomainEvent):
    """信号批准事件"""
    instrument: Instrument
    signal: Signal
    decision: Decision


@dataclass(frozen=True)
class SignalRejected(DomainEvent):
    """信号拒绝事件"""
    instrument: Instrument
    signal: Signal
    reason: str
    gate: str = None  # 哪个风控门拒绝
```

## 5.5 订单事件

```python
@dataclass(frozen=True)
class OrderCreated(DomainEvent):
    """订单创建事件 (本地)"""
    order: Order


@dataclass(frozen=True)
class OrderSubmitted(DomainEvent):
    """订单提交事件"""
    order: Order
    exchange_order_id: str


@dataclass(frozen=True)
class OrderAccepted(DomainEvent):
    """订单接受事件"""
    order: Order


@dataclass(frozen=True)
class OrderPartiallyFilled(DomainEvent):
    """订单部分成交事件"""
    order: Order
    fill: Fill
    remaining_quantity: Decimal


@dataclass(frozen=True)
class OrderFilled(DomainEvent):
    """订单完全成交事件"""
    order: Order
    fill: Fill


@dataclass(frozen=True)
class OrderCancelled(DomainEvent):
    """订单取消事件"""
    order: Order
    reason: str


@dataclass(frozen=True)
class OrderRejected(DomainEvent):
    """订单拒绝事件"""
    order: Order
    reason: str
    error_code: str = None


@dataclass(frozen=True)
class OrderFailed(DomainEvent):
    """订单失败事件"""
    order: Order
    reason: str
    exception: str = None
```

## 5.6 持仓事件

```python
@dataclass(frozen=True)
class PositionOpened(DomainEvent):
    """开仓事件"""
    position: Position
    entry_order: Order


@dataclass(frozen=True)
class PositionIncreased(DomainEvent):
    """加仓事件"""
    position: Position
    added_quantity: Decimal
    new_entry_price: Decimal


@dataclass(frozen=True)
class PositionReduced(DomainEvent):
    """减仓事件"""
    position: Position
    reduced_quantity: Decimal
    realized_pnl: Decimal


@dataclass(frozen=True)
class PositionClosed(DomainEvent):
    """平仓事件"""
    position: Position
    exit_order: Order
    realized_pnl: Decimal
    exit_reason: str  # STOP_LOSS, TAKE_PROFIT, SIGNAL, MANUAL, RISK_CONTROL


@dataclass(frozen=True)
class PositionUpdated(DomainEvent):
    """持仓更新事件 (价格变动导致)"""
    position: Position
    unrealized_pnl: Decimal
```

## 5.7 风控事件

```python
@dataclass(frozen=True)
class RiskStateChanged(DomainEvent):
    """风控状态变化事件"""
    old_state: RiskState
    new_state: RiskState
    reason: str


@dataclass(frozen=True)
class RiskLimitBreached(DomainEvent):
    """风控限制触发事件"""
    limit_type: str        # DAILY_LOSS, DRAWDOWN, CONSECUTIVE_LOSS, etc.
    current_value: Decimal
    threshold: Decimal
    action: str            # REDUCE_POSITION, HALT_TRADING, etc.


@dataclass(frozen=True)
class StopLossMissing(DomainEvent):
    """止损单缺失事件"""
    position: Position
    action: str  # RECREATE, EMERGENCY_CLOSE


@dataclass(frozen=True)
class StopLossTriggered(DomainEvent):
    """止损触发事件"""
    position: Position
    stop_order: Order
    slippage: Decimal


@dataclass(frozen=True)
class CircuitBreakerTriggered(DomainEvent):
    """熔断触发事件"""
    breaker_type: str      # ORDER_RATE, VOLUME, FAILURE, ANOMALY
    reason: str
    action: str
```

## 5.8 系统事件

```python
@dataclass(frozen=True)
class SystemStarted(DomainEvent):
    """系统启动事件"""
    mode: str              # live, paper, backtest
    config: Dict


@dataclass(frozen=True)
class SystemStopped(DomainEvent):
    """系统停止事件"""
    reason: str


@dataclass(frozen=True)
class SystemPaused(DomainEvent):
    """系统暂停事件"""
    reason: str


@dataclass(frozen=True)
class SystemResumed(DomainEvent):
    """系统恢复事件"""
    pass


@dataclass(frozen=True)
class ConnectionLost(DomainEvent):
    """连接断开事件"""
    exchange: str
    reason: str


@dataclass(frozen=True)
class ConnectionRestored(DomainEvent):
    """连接恢复事件"""
    exchange: str
    downtime: timedelta


@dataclass(frozen=True)
class ReconciliationCompleted(DomainEvent):
    """对账完成事件"""
    exchange: str
    result: ReconciliationResult
    discrepancies: List[Dict] = None
```

## 5.9 事件流转图

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                              事件流转全景                                        │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│  市场数据流:                                                                     │
│  ─────────────────────────────────────────────────────────────────────────────  │
│                                                                                  │
│  [交易所] ──→ CandleClosed ──→ [AnalysisService]                                │
│                                       │                                          │
│                                       ▼                                          │
│                               MarketAnalyzed ──→ [StrategyService]              │
│                                                        │                         │
│                                                        ▼                         │
│                                                SignalGenerated ──→ [RiskService]│
│                                                                         │        │
│                            ┌────────────────────────────────────────────┤        │
│                            │                                            │        │
│                            ▼                                            ▼        │
│                    SignalRejected                              SignalApproved    │
│                            │                                            │        │
│                            ▼                                            ▼        │
│                        [日志]                              [ExecutionService]    │
│                                                                         │        │
│                                                                         ▼        │
│                                                                  OrderCreated    │
│                                                                         │        │
│                                                                         ▼        │
│                                                                  OrderSubmitted  │
│                                                                         │        │
│  订单生命周期:                                                          │        │
│  ─────────────────────────────────────────────────────────────────────────────  │
│                                                                         │        │
│                    ┌──────────────────────────────────────┬─────────────┤        │
│                    │                                      │             │        │
│                    ▼                                      ▼             ▼        │
│             OrderAccepted                          OrderRejected  OrderFailed    │
│                    │                                                             │
│         ┌─────────┴─────────┐                                                   │
│         │                   │                                                   │
│         ▼                   ▼                                                   │
│  OrderPartiallyFilled  OrderFilled ──→ [PositionManager]                        │
│         │                   │                  │                                │
│         │                   │                  ▼                                │
│         │                   │          PositionOpened ──→ [RiskService]         │
│         │                   │                  │              │                 │
│         │                   │                  │              ▼                 │
│         │                   │                  │     创建止损单 (OrderCreated)   │
│         │                   │                  │                                │
│         │                   │                  ▼                                │
│         │                   │          [持仓监控循环]                            │
│         │                   │                  │                                │
│         │                   │     ┌────────────┴────────────┐                   │
│         │                   │     │                         │                   │
│         │                   │     ▼                         ▼                   │
│         │                   │ StopLossTriggered       PositionClosed            │
│         │                   │     │                         │                   │
│         │                   │     ▼                         ▼                   │
│         │                   │ PositionClosed          [TradeRecord]             │
│         │                   │                                                   │
│         └───────────────────┴───────────────────────────────────────────────────│
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

---

# 第六部分：核心服务

## 6.1 服务职责总览

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                              核心服务职责划分                                     │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│  ┌─────────────────┐    ┌─────────────────┐    ┌─────────────────┐             │
│  │AnalysisService  │    │StrategyService  │    │  RiskService    │             │
│  │    分析服务      │    │    策略服务      │    │    风控服务     │             │
│  ├─────────────────┤    ├─────────────────┤    ├─────────────────┤             │
│  │ 职责:           │    │ 职责:           │    │ 职责:           │             │
│  │ · 行情分类      │───→│ · 信号生成      │───→│ · 信号审批      │             │
│  │ · 结构分析      │    │ · 策略执行      │    │ · 仓位计算      │             │
│  │ · 段落识别      │    │ · 信号管理      │    │ · 风险评估      │             │
│  │ · 状态维护      │    │                 │    │ · 熔断控制      │             │
│  └─────────────────┘    └─────────────────┘    └────────┬────────┘             │
│                                                          │                      │
│                                                          ▼                      │
│                                                 ┌─────────────────┐             │
│                                                 │ExecutionService │             │
│                                                 │    执行服务      │             │
│                                                 ├─────────────────┤             │
│                                                 │ 职责:           │             │
│                                                 │ · 订单创建      │             │
│                                                 │ · 订单提交      │             │
│                                                 │ · 状态跟踪      │             │
│                                                 │ · 持仓管理      │             │
│                                                 └─────────────────┘             │
│                                                                                  │
│  边界原则:                                                                       │
│  ─────────────────────────────────────────────────────────────────────────────  │
│  1. AnalysisService 只负责"看"，不产生交易动作                                   │
│  2. StrategyService 只负责"判断"，产生信号但不执行                               │
│  3. RiskService 只负责"审批"，决定是否执行和如何执行                             │
│  4. ExecutionService 只负责"执行"，不做任何决策                                  │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

## 6.2 AnalysisService - 分析服务

### 6.2.1 职责边界

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                           AnalysisService 职责边界                               │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│  ✅ 负责 (DO):                          ❌ 不负责 (DON'T):                       │
│  ─────────────────────────────────      ─────────────────────────────────       │
│  · 接收 K线数据                          · 生成交易信号                           │
│  · 计算技术指标                          · 决定买卖方向                           │
│  · 分类行情类型                          · 计算仓位大小                           │
│  · 识别市场结构                          · 提交订单                               │
│  · 检测段落状态                          · 管理持仓                               │
│  · 维护分析上下文                        · 风险控制                               │
│  · 发布分析事件                                                                  │
│                                                                                  │
│  输入: K线数据 (Candle)                                                          │
│  输出: 分析结果 (Analysis) + 事件 (MarketAnalyzed, MarketRegimeChanged, etc.)   │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

### 6.2.2 核心接口

```python
class IAnalysisService(ABC):
    """分析服务接口"""

    @abstractmethod
    def analyze(self, instrument: Instrument, candle: Candle) -> Analysis:
        """
        分析市场状态

        触发时机: 每根K线收盘
        输入: K线数据
        输出: 完整分析结果

        处理流程:
        1. 更新K线缓存
        2. 计算技术指标
        3. 执行行情分类
        4. 分析市场结构
        5. 检测段落状态
        6. 汇总分析结果
        7. 发布分析事件
        """
        pass

    @abstractmethod
    def get_analysis(self, instrument: Instrument) -> Optional[Analysis]:
        """获取最新分析结果"""
        pass

    @abstractmethod
    def get_market_state(self, instrument: Instrument) -> Optional[MarketState]:
        """获取市场状态"""
        pass


class IClassifier(ABC):
    """行情分类器接口 - 可插拔"""

    @abstractmethod
    def classify(self, context: AnalysisContext) -> MarketRegime:
        """分类行情类型"""
        pass


class IStructureAnalyzer(ABC):
    """结构分析器接口 - 可插拔"""

    @abstractmethod
    def analyze(self, context: AnalysisContext) -> StructureAnalysis:
        """分析市场结构"""
        pass


class ISegmentDetector(ABC):
    """段落检测器接口 - 可插拔"""

    @abstractmethod
    def detect(self, context: AnalysisContext,
               structure: StructureAnalysis) -> SegmentState:
        """检测段落状态"""
        pass
```

### 6.2.3 实现设计

```python
class AnalysisService(IAnalysisService):
    """分析服务实现"""

    def __init__(
        self,
        classifier: IClassifier,
        structure_analyzer: IStructureAnalyzer,
        segment_detector: ISegmentDetector,
        event_bus: IEventBusPort
    ):
        self._classifier = classifier
        self._structure_analyzer = structure_analyzer
        self._segment_detector = segment_detector
        self._event_bus = event_bus

        # 状态存储 (按 instrument)
        self._contexts: Dict[str, AnalysisContext] = {}
        self._analyses: Dict[str, Analysis] = {}

    def analyze(self, instrument: Instrument, candle: Candle) -> Analysis:
        """分析市场状态"""

        # 1. 获取或创建上下文
        context = self._get_or_create_context(instrument)

        # 2. 更新K线数据
        context.update_candle(candle)

        # 3. 计算技术指标
        context.calculate_indicators()

        # 4. 行情分类
        old_regime = context.market_state.regime if context.market_state else None
        market_state = self._classify_market(context)

        # 5. 结构分析
        structure = self._structure_analyzer.analyze(context)

        # 6. 段落检测
        old_segment = context.segment_state.current_segment if context.segment_state else None
        segment = self._segment_detector.detect(context, structure)

        # 7. 反逻辑检测
        anti_logic = self._detect_anti_logic(context, structure, segment)

        # 8. 构建分析结果
        analysis = Analysis(
            instrument=instrument,
            timestamp=candle.timestamp,
            market_state=market_state,
            structure=structure,
            segment=segment,
            anti_logic=anti_logic,
            mtf_analysis=context.mtf_analysis,
            context_snapshot=context.snapshot()
        )

        # 9. 更新状态
        context.market_state = market_state
        context.segment_state = segment
        self._analyses[instrument.id] = analysis

        # 10. 发布事件
        self._publish_events(instrument, analysis, old_regime, old_segment)

        return analysis

    def _classify_market(self, context: AnalysisContext) -> MarketState:
        """行情分类"""
        regime = self._classifier.classify(context)

        # 计算方向和波动性
        direction = self._calculate_direction(context)
        volatility = self._calculate_volatility(context)
        momentum = self._calculate_momentum(context)

        return MarketState(
            regime=regime,
            regime_confidence=self._classifier.get_confidence(),
            direction=direction,
            direction_confidence=self._calculate_direction_confidence(context),
            volatility=volatility,
            atr=context.indicators.atr,
            atr_percent=context.indicators.atr_percent,
            momentum=momentum,
            adx=context.indicators.adx,
            updated_at=datetime.utcnow()
        )

    def _publish_events(self, instrument: Instrument, analysis: Analysis,
                        old_regime: MarketRegime, old_segment: SegmentType):
        """发布分析事件"""

        # 始终发布分析完成事件
        self._event_bus.publish(MarketAnalyzed(
            instrument=instrument,
            analysis=analysis
        ))

        # 行情类型变化
        if old_regime and old_regime != analysis.market_state.regime:
            self._event_bus.publish(MarketRegimeChanged(
                instrument=instrument,
                old_regime=old_regime,
                new_regime=analysis.market_state.regime
            ))

        # 段落变化
        if old_segment and old_segment != analysis.segment.current_segment:
            self._event_bus.publish(SegmentChanged(
                instrument=instrument,
                old_segment=old_segment,
                new_segment=analysis.segment.current_segment
            ))

        # 反逻辑检测
        if analysis.anti_logic.detected:
            self._event_bus.publish(AntiLogicDetected(
                instrument=instrument,
                direction=analysis.anti_logic.direction,
                confidence=analysis.anti_logic.confidence,
                conditions=analysis.anti_logic.trigger_conditions
            ))
```

### 6.2.4 分析上下文

```python
@dataclass
class AnalysisContext:
    """分析上下文 - 维护单个品种的分析状态"""

    instrument: Instrument

    # K线缓存 (按周期)
    candles: Dict[str, Deque[Candle]]  # {timeframe: [candles]}

    # 技术指标
    indicators: TechnicalIndicators

    # 当前状态
    market_state: Optional[MarketState] = None
    segment_state: Optional[SegmentState] = None

    # 多周期分析
    mtf_analysis: Dict[str, TimeframeAnalysis] = None

    # 结构数据
    pivots: List[Pivot] = None
    waves: List[Wave] = None

    # 配置
    config: AnalysisConfig = None

    def update_candle(self, candle: Candle) -> None:
        """更新K线数据"""
        timeframe = self.config.primary_timeframe
        if timeframe not in self.candles:
            self.candles[timeframe] = deque(maxlen=self.config.max_candles)
        self.candles[timeframe].append(candle)

    def calculate_indicators(self) -> None:
        """计算技术指标"""
        candles = list(self.candles[self.config.primary_timeframe])

        self.indicators = TechnicalIndicators(
            # 趋势指标
            ema_fast=self._calc_ema(candles, self.config.ema_fast_period),
            ema_slow=self._calc_ema(candles, self.config.ema_slow_period),
            adx=self._calc_adx(candles, self.config.adx_period),

            # 波动指标
            atr=self._calc_atr(candles, self.config.atr_period),
            atr_percent=self._calc_atr_percent(candles),
            bollinger=self._calc_bollinger(candles),

            # 动能指标
            rsi=self._calc_rsi(candles, self.config.rsi_period),
            macd=self._calc_macd(candles),

            # 成交量
            volume_ma=self._calc_volume_ma(candles)
        )

    def snapshot(self) -> Dict:
        """创建快照 (用于回溯和复盘)"""
        return {
            "timestamp": datetime.utcnow().isoformat(),
            "instrument": self.instrument.id,
            "candles": self._serialize_recent_candles(),
            "indicators": self.indicators.to_dict(),
            "market_state": self.market_state.to_dict() if self.market_state else None,
            "segment_state": self.segment_state.to_dict() if self.segment_state else None
        }
```

## 6.3 StrategyService - 策略服务

### 6.3.1 职责边界

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                           StrategyService 职责边界                               │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│  ✅ 负责 (DO):                          ❌ 不负责 (DON'T):                       │
│  ─────────────────────────────────      ─────────────────────────────────       │
│  · 接收分析结果                          · 计算技术指标                           │
│  · 评估交易机会                          · 分类行情类型                           │
│  · 生成交易信号                          · 计算仓位大小                           │
│  · 计算入场/出场价                       · 风险评估                               │
│  · 设定止损止盈                          · 提交订单                               │
│  · 管理信号生命周期                      · 管理持仓                               │
│                                                                                  │
│  输入: 分析结果 (Analysis)                                                       │
│  输出: 交易信号 (Signal) + 事件 (SignalGenerated)                                │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

### 6.3.2 核心接口

```python
class IStrategyService(ABC):
    """策略服务接口"""

    @abstractmethod
    def evaluate(self, instrument: Instrument, analysis: Analysis) -> Optional[Signal]:
        """
        评估交易机会

        触发时机: 收到 MarketAnalyzed 事件
        输入: 分析结果
        输出: 交易信号 (可能为空)

        处理流程:
        1. 检查策略前置条件
        2. 获取当前持仓状态
        3. 评估入场/出场机会
        4. 生成交易信号
        5. 发布信号事件
        """
        pass

    @abstractmethod
    def register_strategy(self, strategy: IStrategy) -> None:
        """注册策略"""
        pass

    @abstractmethod
    def get_active_signals(self, instrument: Instrument = None) -> List[Signal]:
        """获取活跃信号"""
        pass


class IStrategy(ABC):
    """策略接口 - 可插拔"""

    @property
    @abstractmethod
    def name(self) -> str:
        """策略名称"""
        pass

    @property
    @abstractmethod
    def instruments(self) -> List[Instrument]:
        """适用品种"""
        pass

    @abstractmethod
    def should_enter(self, analysis: Analysis,
                     position: Optional[Position]) -> Optional[SignalDirection]:
        """
        判断是否入场

        返回: 入场方向 或 None (不入场)
        """
        pass

    @abstractmethod
    def should_exit(self, analysis: Analysis,
                    position: Position) -> Optional[SignalDirection]:
        """
        判断是否出场

        返回: 出场方向 或 None (不出场)
        """
        pass

    @abstractmethod
    def calculate_entry(self, analysis: Analysis,
                        direction: SignalDirection) -> Tuple[Decimal, Decimal, Decimal]:
        """
        计算入场参数

        返回: (入场价, 止损价, 止盈价)
        """
        pass

    @abstractmethod
    def get_confidence(self, analysis: Analysis) -> float:
        """获取信号置信度"""
        pass
```

### 6.3.3 实现设计

```python
class StrategyService(IStrategyService):
    """策略服务实现"""

    def __init__(
        self,
        event_bus: IEventBusPort,
        position_repo: IPositionRepository
    ):
        self._event_bus = event_bus
        self._position_repo = position_repo

        # 策略注册表
        self._strategies: Dict[str, IStrategy] = {}

        # 活跃信号
        self._active_signals: Dict[str, Signal] = {}  # {signal_id: Signal}

        # 订阅分析事件
        self._event_bus.subscribe(MarketAnalyzed, self._on_market_analyzed)

    def _on_market_analyzed(self, event: MarketAnalyzed) -> None:
        """处理市场分析事件"""
        signal = self.evaluate(event.instrument, event.analysis)
        if signal:
            self._publish_signal(signal)

    def evaluate(self, instrument: Instrument, analysis: Analysis) -> Optional[Signal]:
        """评估交易机会"""

        # 1. 获取适用策略
        strategies = self._get_strategies_for(instrument)
        if not strategies:
            return None

        # 2. 获取当前持仓
        position = self._position_repo.get_position(instrument.id)

        # 3. 评估每个策略
        for strategy in strategies:
            signal = self._evaluate_strategy(strategy, analysis, position)
            if signal:
                return signal  # 首个有效信号

        return None

    def _evaluate_strategy(self, strategy: IStrategy, analysis: Analysis,
                           position: Optional[Position]) -> Optional[Signal]:
        """评估单个策略"""

        instrument = analysis.instrument

        # 有持仓: 检查出场
        if position and position.is_open:
            exit_direction = strategy.should_exit(analysis, position)
            if exit_direction:
                return self._create_exit_signal(
                    strategy, analysis, position, exit_direction
                )

        # 无持仓: 检查入场
        else:
            entry_direction = strategy.should_enter(analysis, position)
            if entry_direction:
                return self._create_entry_signal(
                    strategy, analysis, entry_direction
                )

        return None

    def _create_entry_signal(self, strategy: IStrategy, analysis: Analysis,
                             direction: SignalDirection) -> Signal:
        """创建入场信号"""

        entry_price, stop_loss, take_profit = strategy.calculate_entry(
            analysis, direction
        )

        signal = Signal(
            id=str(uuid4()),
            instrument=analysis.instrument,
            strategy=strategy.name,
            direction=direction,
            entry_price=entry_price,
            stop_loss=stop_loss,
            take_profit=take_profit,
            confidence=strategy.get_confidence(analysis),
            size_hint=1.0,  # 默认满仓系数，由 RiskService 调整
            timeframe=analysis.context_snapshot.get("timeframe", "1h"),
            reason=self._build_signal_reason(analysis, direction),
            analysis_snapshot=analysis.context_snapshot,
            valid_until=datetime.utcnow() + timedelta(hours=4),
            generated_at=datetime.utcnow()
        )

        self._active_signals[signal.id] = signal
        return signal

    def _create_exit_signal(self, strategy: IStrategy, analysis: Analysis,
                            position: Position,
                            direction: SignalDirection) -> Signal:
        """创建出场信号"""

        signal = Signal(
            id=str(uuid4()),
            instrument=analysis.instrument,
            strategy=strategy.name,
            direction=direction,
            entry_price=position.current_price,  # 当前价出场
            stop_loss=None,
            take_profit=None,
            confidence=strategy.get_confidence(analysis),
            size_hint=1.0,  # 全部平仓
            timeframe=analysis.context_snapshot.get("timeframe", "1h"),
            reason=f"Exit signal from {strategy.name}",
            analysis_snapshot=analysis.context_snapshot,
            valid_until=datetime.utcnow() + timedelta(minutes=30),
            generated_at=datetime.utcnow()
        )

        self._active_signals[signal.id] = signal
        return signal

    def _publish_signal(self, signal: Signal) -> None:
        """发布信号事件"""
        self._event_bus.publish(SignalGenerated(
            instrument=signal.instrument,
            signal=signal
        ))

    def _build_signal_reason(self, analysis: Analysis,
                             direction: SignalDirection) -> str:
        """构建信号原因描述"""
        parts = []

        # 行情类型
        parts.append(f"Regime: {analysis.market_state.regime.value}")

        # 段落状态
        parts.append(f"Segment: {analysis.segment.current_segment.value}")

        # 方向
        parts.append(f"Direction: {direction.value}")

        # 反逻辑
        if analysis.anti_logic.detected:
            parts.append("Anti-Logic detected")

        return " | ".join(parts)
```

### 6.3.4 策略示例 - 反逻辑A策略

```python
class AntiLogicAStrategy(IStrategy):
    """反逻辑A策略实现"""

    def __init__(self, config: AntiLogicAConfig):
        self._config = config
        self._instruments = config.instruments

    @property
    def name(self) -> str:
        return "anti_logic_a"

    @property
    def instruments(self) -> List[Instrument]:
        return self._instruments

    def should_enter(self, analysis: Analysis,
                     position: Optional[Position]) -> Optional[SignalDirection]:
        """判断是否入场"""

        # 已有持仓，不入场
        if position and position.is_open:
            return None

        # 检查反逻辑A条件
        if not analysis.anti_logic.detected:
            return None

        # 置信度检查
        if analysis.anti_logic.confidence < self._config.min_confidence:
            return None

        # 行情类型过滤
        if analysis.market_state.regime not in self._config.allowed_regimes:
            return None

        # 返回入场方向
        if analysis.anti_logic.direction == TrendDirection.BULLISH:
            return SignalDirection.LONG
        elif analysis.anti_logic.direction == TrendDirection.BEARISH:
            return SignalDirection.SHORT

        return None

    def should_exit(self, analysis: Analysis,
                    position: Position) -> Optional[SignalDirection]:
        """判断是否出场"""

        # 检查持仓时间
        holding_time = datetime.utcnow() - position.opened_at
        if holding_time > self._config.max_holding_time:
            if position.side == PositionSide.LONG:
                return SignalDirection.CLOSE_LONG
            else:
                return SignalDirection.CLOSE_SHORT

        # 检查段落变化 (段落结束则出场)
        if analysis.segment.current_segment != self._config.target_segment:
            if position.side == PositionSide.LONG:
                return SignalDirection.CLOSE_LONG
            else:
                return SignalDirection.CLOSE_SHORT

        return None

    def calculate_entry(self, analysis: Analysis,
                        direction: SignalDirection) -> Tuple[Decimal, Decimal, Decimal]:
        """计算入场参数"""

        current_price = analysis.context_snapshot["last_price"]
        atr = analysis.market_state.atr

        if direction == SignalDirection.LONG:
            entry = current_price
            stop_loss = entry - (atr * self._config.stop_loss_atr_multiple)
            take_profit = entry + (atr * self._config.take_profit_atr_multiple)
        else:
            entry = current_price
            stop_loss = entry + (atr * self._config.stop_loss_atr_multiple)
            take_profit = entry - (atr * self._config.take_profit_atr_multiple)

        return entry, stop_loss, take_profit

    def get_confidence(self, analysis: Analysis) -> float:
        """获取信号置信度"""
        base_confidence = analysis.anti_logic.confidence

        # 根据行情类型调整
        regime_factor = self._config.regime_confidence_factors.get(
            analysis.market_state.regime, 0.8
        )

        return base_confidence * regime_factor
```

## 6.4 RiskService - 风控服务

### 6.4.1 职责边界

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                            RiskService 职责边界                                  │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│  ✅ 负责 (DO):                          ❌ 不负责 (DON'T):                       │
│  ─────────────────────────────────      ─────────────────────────────────       │
│  · 接收交易信号                          · 分析市场                               │
│  · 评估风险水平                          · 生成信号                               │
│  · 审批/拒绝信号                         · 提交订单                               │
│  · 计算仓位大小                          · 跟踪订单状态                           │
│  · 调整杠杆/止损                         · 管理持仓生命周期                        │
│  · 执行风控规则                                                                  │
│  · 触发熔断机制                                                                  │
│  · 发布风控事件                                                                  │
│                                                                                  │
│  输入: 交易信号 (Signal)                                                         │
│  输出: 交易决策 (Decision) + 事件 (SignalApproved/Rejected, RiskLimitBreached)  │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

### 6.4.2 风控门设计

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                              风控门处理流程                                       │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│                              ┌──────────────┐                                   │
│                              │   Signal     │                                   │
│                              └──────┬───────┘                                   │
│                                     │                                           │
│                                     ▼                                           │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │                         Gate 1: SystemGate                              │   │
│  │  · 系统状态检查 (是否暂停/熔断)                                          │   │
│  │  · 连接状态检查                                                         │   │
│  └────────────────────────────────┬────────────────────────────────────────┘   │
│                                   │ PASS                                        │
│                                   ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │                         Gate 2: InstrumentGate                          │   │
│  │  · 品种是否启用                                                         │   │
│  │  · 是否在允许交易时间                                                    │   │
│  │  · 品种级别限制检查                                                      │   │
│  └────────────────────────────────┬────────────────────────────────────────┘   │
│                                   │ PASS                                        │
│                                   ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │                         Gate 3: AccountGate                             │   │
│  │  · 余额是否充足                                                         │   │
│  │  · 保证金率检查                                                         │   │
│  │  · 日亏损限制检查                                                        │   │
│  │  · 回撤限制检查                                                         │   │
│  └────────────────────────────────┬────────────────────────────────────────┘   │
│                                   │ PASS                                        │
│                                   ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │                         Gate 4: PositionGate                            │   │
│  │  · 最大持仓数量限制                                                      │   │
│  │  · 单品种最大仓位                                                        │   │
│  │  · 同方向持仓限制                                                        │   │
│  │  · 总敞口限制                                                           │   │
│  └────────────────────────────────┬────────────────────────────────────────┘   │
│                                   │ PASS                                        │
│                                   ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │                         Gate 5: SignalGate                              │   │
│  │  · 信号置信度检查                                                        │   │
│  │  · 盈亏比检查                                                           │   │
│  │  · 信号有效期检查                                                        │   │
│  │  · 重复信号检查                                                         │   │
│  └────────────────────────────────┬────────────────────────────────────────┘   │
│                                   │ PASS                                        │
│                                   ▼                                            │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │                       PositionSizer                                     │   │
│  │  · 根据风险参数计算仓位大小                                              │   │
│  │  · 调整杠杆倍数                                                         │   │
│  │  · 确定最终下单数量                                                      │   │
│  └────────────────────────────────┬────────────────────────────────────────┘   │
│                                   │                                            │
│                                   ▼                                            │
│                              ┌──────────────┐                                   │
│                              │  Decision    │                                   │
│                              │  (Approved)  │                                   │
│                              └──────────────┘                                   │
│                                                                                  │
│  任何 Gate 拒绝 → Decision (Rejected) + 拒绝原因                                 │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

### 6.4.3 核心接口

```python
class IRiskService(ABC):
    """风控服务接口"""

    @abstractmethod
    def evaluate(self, signal: Signal) -> Decision:
        """
        评估信号风险

        触发时机: 收到 SignalGenerated 事件
        输入: 交易信号
        输出: 交易决策 (批准/拒绝)

        处理流程:
        1. 依次通过各风控门
        2. 任一门拒绝则返回拒绝决策
        3. 全部通过则计算仓位并返回批准决策
        """
        pass

    @abstractmethod
    def check_position_risk(self, position: Position) -> RiskAssessment:
        """检查持仓风险"""
        pass

    @abstractmethod
    def trigger_circuit_breaker(self, breaker_type: str, reason: str) -> None:
        """触发熔断"""
        pass


class IRiskGate(ABC):
    """风控门接口 - 可插拔"""

    @property
    @abstractmethod
    def name(self) -> str:
        """门名称"""
        pass

    @property
    @abstractmethod
    def order(self) -> int:
        """执行顺序 (小的先执行)"""
        pass

    @abstractmethod
    def check(self, signal: Signal, context: RiskContext) -> GateResult:
        """
        检查信号是否通过

        返回: GateResult(passed, reason, adjustments)
        """
        pass


class IPositionSizer(ABC):
    """仓位计算器接口"""

    @abstractmethod
    def calculate(self, signal: Signal, context: RiskContext) -> PositionSize:
        """
        计算仓位大小

        返回: PositionSize(quantity, leverage, notional_value)
        """
        pass
```

### 6.4.4 实现设计

```python
class RiskService(IRiskService):
    """风控服务实现"""

    def __init__(
        self,
        gates: List[IRiskGate],
        position_sizer: IPositionSizer,
        event_bus: IEventBusPort,
        account_repo: IAccountRepository,
        position_repo: IPositionRepository,
        config: RiskConfig
    ):
        # 按 order 排序风控门
        self._gates = sorted(gates, key=lambda g: g.order)
        self._position_sizer = position_sizer
        self._event_bus = event_bus
        self._account_repo = account_repo
        self._position_repo = position_repo
        self._config = config

        # 风控状态
        self._risk_state = RiskState.NORMAL
        self._circuit_breakers: Dict[str, CircuitBreaker] = {}

        # 订阅信号事件
        self._event_bus.subscribe(SignalGenerated, self._on_signal_generated)

    def _on_signal_generated(self, event: SignalGenerated) -> None:
        """处理信号生成事件"""
        decision = self.evaluate(event.signal)
        self._publish_decision(event.instrument, event.signal, decision)

    def evaluate(self, signal: Signal) -> Decision:
        """评估信号风险"""

        # 1. 构建风控上下文
        context = self._build_risk_context(signal)

        # 2. 依次通过风控门
        adjustments = []
        for gate in self._gates:
            result = gate.check(signal, context)

            if not result.passed:
                # 拒绝
                return Decision.reject(
                    signal=signal,
                    reason=result.reason,
                    gate=gate.name
                )

            # 记录调整
            if result.adjustments:
                adjustments.extend(result.adjustments)

        # 3. 计算仓位
        position_size = self._position_sizer.calculate(signal, context)

        # 4. 返回批准决策
        return Decision.approve(
            signal=signal,
            size=position_size.quantity,
            adjustments=adjustments
        )

    def _build_risk_context(self, signal: Signal) -> RiskContext:
        """构建风控上下文"""
        account = self._account_repo.get_account(signal.instrument.exchange)
        positions = self._position_repo.get_positions(open_only=True)

        return RiskContext(
            account=account,
            positions=positions,
            current_drawdown=self._calculate_drawdown(account),
            daily_pnl=self._calculate_daily_pnl(),
            consecutive_losses=self._get_consecutive_losses(),
            risk_state=self._risk_state,
            config=self._config
        )

    def _publish_decision(self, instrument: Instrument, signal: Signal,
                          decision: Decision) -> None:
        """发布决策事件"""
        if decision.approved:
            self._event_bus.publish(SignalApproved(
                instrument=instrument,
                signal=signal,
                decision=decision
            ))
        else:
            self._event_bus.publish(SignalRejected(
                instrument=instrument,
                signal=signal,
                reason=decision.rejection_reason,
                gate=decision.rejection_gate
            ))

    def trigger_circuit_breaker(self, breaker_type: str, reason: str) -> None:
        """触发熔断"""
        self._risk_state = RiskState.CIRCUIT_BREAKER

        self._event_bus.publish(CircuitBreakerTriggered(
            breaker_type=breaker_type,
            reason=reason,
            action="HALT_NEW_POSITIONS"
        ))
```

### 6.4.5 风控门实现示例

```python
class AccountGate(IRiskGate):
    """账户风控门"""

    @property
    def name(self) -> str:
        return "account_gate"

    @property
    def order(self) -> int:
        return 30

    def check(self, signal: Signal, context: RiskContext) -> GateResult:
        """检查账户风险"""
        config = context.config

        # 1. 日亏损限制
        if context.daily_pnl < 0:
            daily_loss_percent = abs(context.daily_pnl) / context.account.total_equity
            if daily_loss_percent >= config.max_daily_loss_percent:
                return GateResult(
                    passed=False,
                    reason=f"Daily loss limit reached: {daily_loss_percent:.2%}"
                )

        # 2. 回撤限制
        if context.current_drawdown >= config.max_drawdown_percent:
            return GateResult(
                passed=False,
                reason=f"Max drawdown reached: {context.current_drawdown:.2%}"
            )

        # 3. 连续亏损限制
        if context.consecutive_losses >= config.max_consecutive_losses:
            return GateResult(
                passed=False,
                reason=f"Consecutive losses: {context.consecutive_losses}"
            )

        # 4. 保证金率检查
        if context.account.margin_ratio < config.min_margin_ratio:
            return GateResult(
                passed=False,
                reason=f"Margin ratio too low: {context.account.margin_ratio:.2%}"
            )

        return GateResult(passed=True)


class PositionGate(IRiskGate):
    """持仓风控门"""

    @property
    def name(self) -> str:
        return "position_gate"

    @property
    def order(self) -> int:
        return 40

    def check(self, signal: Signal, context: RiskContext) -> GateResult:
        """检查持仓风险"""
        config = context.config

        # 1. 最大持仓数量
        open_positions = [p for p in context.positions if p.is_open]
        if len(open_positions) >= config.max_open_positions:
            return GateResult(
                passed=False,
                reason=f"Max positions reached: {len(open_positions)}"
            )

        # 2. 单品种最大仓位
        instrument_position = next(
            (p for p in open_positions if p.instrument.id == signal.instrument.id),
            None
        )
        if instrument_position:
            max_notional = context.account.total_equity * config.max_single_position_percent
            if instrument_position.notional_value >= max_notional:
                return GateResult(
                    passed=False,
                    reason=f"Max position size for {signal.instrument.symbol}"
                )

        # 3. 总敞口限制
        total_exposure = sum(p.notional_value for p in open_positions)
        max_exposure = context.account.total_equity * config.max_total_exposure_percent
        if total_exposure >= max_exposure:
            return GateResult(
                passed=False,
                reason=f"Max exposure reached: {total_exposure}"
            )

        return GateResult(passed=True)
```

### 6.4.6 仓位计算器

```python
class FixedRiskPositionSizer(IPositionSizer):
    """固定风险仓位计算器 (每笔交易风险固定)"""

    def __init__(self, config: PositionSizerConfig):
        self._config = config

    def calculate(self, signal: Signal, context: RiskContext) -> PositionSize:
        """
        计算仓位大小

        公式: 仓位 = (账户权益 × 单笔风险比例) / (入场价 - 止损价)
        """
        account = context.account
        equity = account.total_equity

        # 单笔风险金额
        risk_amount = equity * self._config.risk_per_trade

        # 每单位风险 (入场价与止损价的差)
        if signal.direction in (SignalDirection.LONG, SignalDirection.CLOSE_SHORT):
            risk_per_unit = signal.entry_price - signal.stop_loss
        else:
            risk_per_unit = signal.stop_loss - signal.entry_price

        # 基础数量
        if risk_per_unit > 0:
            quantity = risk_amount / risk_per_unit
        else:
            quantity = Decimal("0")

        # 应用信号的 size_hint
        quantity = quantity * Decimal(str(signal.size_hint))

        # 应用最大仓位限制
        max_quantity = self._calculate_max_quantity(signal, context)
        quantity = min(quantity, max_quantity)

        # 精度调整
        quantity = self._round_quantity(quantity, signal.instrument)

        # 计算杠杆
        leverage = self._calculate_leverage(signal, context)

        # 名义价值
        notional_value = quantity * signal.entry_price

        return PositionSize(
            quantity=quantity,
            leverage=leverage,
            notional_value=notional_value,
            risk_amount=risk_amount
        )

    def _calculate_max_quantity(self, signal: Signal, context: RiskContext) -> Decimal:
        """计算最大数量"""
        # 基于可用余额
        available = context.account.available_balance
        max_notional = available * self._config.max_position_percent
        return max_notional / signal.entry_price

    def _calculate_leverage(self, signal: Signal, context: RiskContext) -> int:
        """计算杠杆"""
        # 根据波动率调整杠杆
        # 高波动 → 低杠杆
        base_leverage = self._config.base_leverage
        # TODO: 根据 ATR% 调整
        return base_leverage

    def _round_quantity(self, quantity: Decimal, instrument: Instrument) -> Decimal:
        """精度调整"""
        precision = instrument.quantity_precision
        return quantity.quantize(Decimal(10) ** -precision, rounding=ROUND_DOWN)
```

## 6.5 ExecutionService - 执行服务

### 6.5.1 职责边界

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                          ExecutionService 职责边界                               │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│  ✅ 负责 (DO):                          ❌ 不负责 (DON'T):                       │
│  ─────────────────────────────────      ─────────────────────────────────       │
│  · 接收交易决策                          · 分析市场                               │
│  · 创建订单对象                          · 生成信号                               │
│  · 提交订单到交易所                      · 评估风险                               │
│  · 跟踪订单状态                          · 计算仓位大小                           │
│  · 管理 InFlightOrder                   · 决定是否交易                            │
│  · 处理订单回报                                                                  │
│  · 管理持仓生命周期                                                              │
│  · 创建止损/止盈单                                                               │
│  · 发布订单/持仓事件                                                             │
│                                                                                  │
│  输入: 交易决策 (Decision)                                                       │
│  输出: 订单 + 事件 (OrderCreated, OrderFilled, PositionOpened, etc.)            │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

### 6.5.2 InFlightOrder 机制

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                           InFlightOrder 机制                                     │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│  问题: 订单提交后、收到确认前，存在状态不一致的窗口期                              │
│                                                                                  │
│  时间线:                                                                         │
│  ─────────────────────────────────────────────────────────────────────────────  │
│                                                                                  │
│  T0          T1              T2              T3                                  │
│  │           │               │               │                                   │
│  │  创建订单  │  发送请求     │  收到响应      │  更新状态                        │
│  │           │               │               │                                   │
│  ├───────────┼───────────────┼───────────────┤                                  │
│  │           │               │               │                                   │
│  │           │◄─────────────►│               │                                   │
│  │           │  危险窗口期    │               │                                   │
│  │           │               │               │                                   │
│                                                                                  │
│  在危险窗口期内:                                                                  │
│  · 订单已发出但未确认                                                            │
│  · 本地不知道订单是否成功                                                        │
│  · 可能收到其他信号，导致重复下单                                                 │
│  · 系统重启会丢失订单信息                                                        │
│                                                                                  │
│  解决方案: InFlightOrder                                                         │
│  ─────────────────────────────────────────────────────────────────────────────  │
│                                                                                  │
│  1. 创建订单时，同时创建 InFlightOrder 记录                                       │
│  2. InFlightOrder 立即持久化到存储                                               │
│  3. 提交订单后，持仓计算要考虑 InFlightOrder                                      │
│  4. 收到确认后，InFlightOrder 转为正式订单                                        │
│  5. 系统重启时，检查并恢复 InFlightOrder                                          │
│                                                                                  │
│  InFlightOrder 生命周期:                                                         │
│  ─────────────────────────────────────────────────────────────────────────────  │
│                                                                                  │
│  CREATED ──→ SUBMITTING ──→ SUBMITTED ──→ (Order Created)                       │
│     │             │              │                                              │
│     │             │              └──→ TIMEOUT ──→ RECONCILE                     │
│     │             │                                                             │
│     │             └──→ FAILED ──→ CLEANUP                                       │
│     │                                                                           │
│     └──→ CANCELLED                                                              │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

### 6.5.3 核心接口

```python
class IExecutionService(ABC):
    """执行服务接口"""

    @abstractmethod
    async def execute(self, decision: Decision) -> ExecutionResult:
        """
        执行交易决策

        触发时机: 收到 SignalApproved 事件
        输入: 批准的决策
        输出: 执行结果

        处理流程:
        1. 创建订单对象
        2. 创建 InFlightOrder
        3. 持久化 InFlightOrder
        4. 提交订单到交易所
        5. 等待确认 / 处理超时
        6. 更新订单状态
        7. 发布事件
        """
        pass

    @abstractmethod
    async def cancel_order(self, order_id: str, reason: str) -> CancelResult:
        """取消订单"""
        pass

    @abstractmethod
    async def create_stop_loss(self, position: Position) -> Order:
        """创建止损单"""
        pass

    @abstractmethod
    async def create_take_profit(self, position: Position) -> Order:
        """创建止盈单"""
        pass

    @abstractmethod
    def get_order(self, order_id: str) -> Optional[Order]:
        """获取订单"""
        pass

    @abstractmethod
    def get_inflight_orders(self) -> List[InFlightOrder]:
        """获取在途订单"""
        pass


@dataclass
class InFlightOrder:
    """在途订单"""

    id: str
    order: Order
    state: InFlightState
    created_at: datetime
    submitted_at: datetime = None
    timeout_at: datetime = None
    retry_count: int = 0
    last_error: str = None


class InFlightState(Enum):
    """在途订单状态"""
    CREATED = "created"
    SUBMITTING = "submitting"
    SUBMITTED = "submitted"
    TIMEOUT = "timeout"
    FAILED = "failed"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
```

### 6.5.4 实现设计

```python
class ExecutionService(IExecutionService):
    """执行服务实现"""

    def __init__(
        self,
        broker: IBrokerPort,
        storage: IStoragePort,
        event_bus: IEventBusPort,
        config: ExecutionConfig
    ):
        self._broker = broker
        self._storage = storage
        self._event_bus = event_bus
        self._config = config

        # 内存缓存
        self._orders: Dict[str, Order] = {}
        self._inflight_orders: Dict[str, InFlightOrder] = {}
        self._positions: Dict[str, Position] = {}

        # 订阅决策事件
        self._event_bus.subscribe(SignalApproved, self._on_signal_approved)

        # 订阅订单更新事件 (来自 Broker)
        self._event_bus.subscribe(OrderUpdate, self._on_order_update)

    async def _on_signal_approved(self, event: SignalApproved) -> None:
        """处理批准的信号"""
        result = await self.execute(event.decision)
        if not result.success:
            # TODO: 处理执行失败
            pass

    async def execute(self, decision: Decision) -> ExecutionResult:
        """执行交易决策"""

        signal = decision.signal

        # 1. 创建订单
        order = self._create_order(decision)

        # 2. 创建 InFlightOrder
        inflight = InFlightOrder(
            id=order.id,
            order=order,
            state=InFlightState.CREATED,
            created_at=datetime.utcnow(),
            timeout_at=datetime.utcnow() + self._config.order_timeout
        )

        # 3. 持久化 InFlightOrder (先持久化再提交)
        await self._storage.save_state(f"inflight:{order.id}", inflight)
        self._inflight_orders[order.id] = inflight

        # 4. 发布订单创建事件
        self._event_bus.publish(OrderCreated(order=order))

        # 5. 提交订单
        try:
            inflight.state = InFlightState.SUBMITTING
            inflight.submitted_at = datetime.utcnow()

            result = await self._broker.submit_order(order)

            if result.success:
                # 更新订单状态
                order.state = OrderState.SUBMITTED
                order.exchange_order_id = result.exchange_order_id
                order.submitted_at = datetime.utcnow()

                inflight.state = InFlightState.SUBMITTED

                # 发布提交事件
                self._event_bus.publish(OrderSubmitted(
                    order=order,
                    exchange_order_id=result.exchange_order_id
                ))

                # 持久化
                await self._storage.save_order(order)
                await self._storage.save_state(f"inflight:{order.id}", inflight)

                return ExecutionResult(success=True, order=order)

            else:
                # 提交失败
                order.state = OrderState.FAILED
                inflight.state = InFlightState.FAILED
                inflight.last_error = result.error

                self._event_bus.publish(OrderFailed(
                    order=order,
                    reason=result.error
                ))

                return ExecutionResult(success=False, error=result.error)

        except Exception as e:
            # 异常处理
            inflight.state = InFlightState.FAILED
            inflight.last_error = str(e)

            self._event_bus.publish(OrderFailed(
                order=order,
                reason=str(e),
                exception=str(e)
            ))

            return ExecutionResult(success=False, error=str(e))

    def _create_order(self, decision: Decision) -> Order:
        """创建订单对象"""
        signal = decision.signal

        # 确定订单方向
        if signal.direction == SignalDirection.LONG:
            side = OrderSide.BUY
        elif signal.direction == SignalDirection.SHORT:
            side = OrderSide.SELL
        elif signal.direction == SignalDirection.CLOSE_LONG:
            side = OrderSide.SELL
        else:  # CLOSE_SHORT
            side = OrderSide.BUY

        # 确定订单类型
        order_type = self._config.default_order_type  # LIMIT or MARKET

        return Order(
            id=str(uuid4()),
            client_order_id=self._generate_client_order_id(),
            instrument=signal.instrument,
            side=side,
            type=order_type,
            time_in_force=TimeInForce.GTC,
            quantity=decision.actual_size,
            price=signal.entry_price if order_type == OrderType.LIMIT else None,
            state=OrderState.PENDING_NEW,
            signal_id=signal.id,
            strategy=signal.strategy,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow()
        )

    async def _on_order_update(self, event: OrderUpdate) -> None:
        """处理订单更新"""
        order_id = event.client_order_id

        # 获取订单
        order = self._orders.get(order_id)
        if not order:
            order = await self._storage.get_order(order_id)
        if not order:
            return

        # 更新状态
        old_state = order.state
        order.state = event.state
        order.filled_quantity = event.filled_quantity
        order.avg_fill_price = event.avg_fill_price
        order.updated_at = datetime.utcnow()

        # 处理成交
        if event.state == OrderState.FILLED:
            order.filled_at = datetime.utcnow()
            await self._handle_order_filled(order, event.fill)

        elif event.state == OrderState.PARTIALLY_FILLED:
            await self._handle_order_partial_filled(order, event.fill)

        elif event.state == OrderState.CANCELLED:
            self._event_bus.publish(OrderCancelled(
                order=order,
                reason=event.reason or "Unknown"
            ))

        elif event.state == OrderState.REJECTED:
            self._event_bus.publish(OrderRejected(
                order=order,
                reason=event.reason or "Unknown",
                error_code=event.error_code
            ))

        # 更新 InFlightOrder
        if order_id in self._inflight_orders:
            inflight = self._inflight_orders[order_id]
            if order.state.is_final():
                inflight.state = InFlightState.COMPLETED
                del self._inflight_orders[order_id]
                await self._storage.delete_state(f"inflight:{order_id}")

        # 持久化
        await self._storage.save_order(order)

    async def _handle_order_filled(self, order: Order, fill: Fill) -> None:
        """处理订单完全成交"""

        # 发布成交事件
        self._event_bus.publish(OrderFilled(order=order, fill=fill))

        # 更新或创建持仓
        position = await self._update_position(order, fill)

        # 如果是开仓，创建止损单
        if position.state == PositionState.OPEN and not position.stop_loss_order_id:
            await self._create_stop_loss_order(position, order)

    async def _update_position(self, order: Order, fill: Fill) -> Position:
        """更新持仓"""
        instrument_id = order.instrument.id
        position = self._positions.get(instrument_id)

        if order.side == OrderSide.BUY:
            # 买入
            if not position or not position.is_open:
                # 开多仓
                position = Position(
                    id=str(uuid4()),
                    instrument=order.instrument,
                    side=PositionSide.LONG,
                    quantity=fill.quantity,
                    entry_price=fill.price,
                    current_price=fill.price,
                    unrealized_pnl=Decimal("0"),
                    realized_pnl=Decimal("0"),
                    margin=self._calculate_margin(order, fill),
                    leverage=1,  # TODO: 从配置获取
                    entry_order_ids=[order.id],
                    state=PositionState.OPEN,
                    signal_id=order.signal_id,
                    strategy=order.strategy,
                    opened_at=datetime.utcnow(),
                    updated_at=datetime.utcnow()
                )
                self._positions[instrument_id] = position

                self._event_bus.publish(PositionOpened(
                    position=position,
                    entry_order=order
                ))

            elif position.side == PositionSide.LONG:
                # 加仓
                old_quantity = position.quantity
                position.quantity += fill.quantity
                position.entry_price = (
                    (position.entry_price * old_quantity + fill.price * fill.quantity)
                    / position.quantity
                )
                position.entry_order_ids.append(order.id)
                position.updated_at = datetime.utcnow()

                self._event_bus.publish(PositionIncreased(
                    position=position,
                    added_quantity=fill.quantity,
                    new_entry_price=position.entry_price
                ))

            else:
                # 平空仓
                await self._close_position(position, order, fill)

        else:
            # 卖出
            if not position or not position.is_open:
                # 开空仓
                position = Position(
                    id=str(uuid4()),
                    instrument=order.instrument,
                    side=PositionSide.SHORT,
                    quantity=fill.quantity,
                    entry_price=fill.price,
                    current_price=fill.price,
                    unrealized_pnl=Decimal("0"),
                    realized_pnl=Decimal("0"),
                    margin=self._calculate_margin(order, fill),
                    leverage=1,
                    entry_order_ids=[order.id],
                    state=PositionState.OPEN,
                    signal_id=order.signal_id,
                    strategy=order.strategy,
                    opened_at=datetime.utcnow(),
                    updated_at=datetime.utcnow()
                )
                self._positions[instrument_id] = position

                self._event_bus.publish(PositionOpened(
                    position=position,
                    entry_order=order
                ))

            elif position.side == PositionSide.SHORT:
                # 加空仓
                old_quantity = position.quantity
                position.quantity += fill.quantity
                position.entry_price = (
                    (position.entry_price * old_quantity + fill.price * fill.quantity)
                    / position.quantity
                )
                position.entry_order_ids.append(order.id)
                position.updated_at = datetime.utcnow()

                self._event_bus.publish(PositionIncreased(
                    position=position,
                    added_quantity=fill.quantity,
                    new_entry_price=position.entry_price
                ))

            else:
                # 平多仓
                await self._close_position(position, order, fill)

        # 持久化
        await self._storage.save_position(position)
        return position

    async def _close_position(self, position: Position, order: Order, fill: Fill) -> None:
        """平仓"""

        # 计算盈亏
        if position.side == PositionSide.LONG:
            pnl = (fill.price - position.entry_price) * fill.quantity
        else:
            pnl = (position.entry_price - fill.price) * fill.quantity

        pnl -= fill.fee  # 扣除手续费

        if fill.quantity >= position.quantity:
            # 全部平仓
            position.quantity = Decimal("0")
            position.side = PositionSide.FLAT
            position.state = PositionState.CLOSED
            position.realized_pnl += pnl
            position.closed_at = datetime.utcnow()

            # 取消止损/止盈单
            if position.stop_loss_order_id:
                await self.cancel_order(position.stop_loss_order_id, "Position closed")
            if position.take_profit_order_id:
                await self.cancel_order(position.take_profit_order_id, "Position closed")

            self._event_bus.publish(PositionClosed(
                position=position,
                exit_order=order,
                realized_pnl=pnl,
                exit_reason="SIGNAL"  # 或 STOP_LOSS, TAKE_PROFIT
            ))

        else:
            # 部分平仓
            position.quantity -= fill.quantity
            position.realized_pnl += pnl
            position.updated_at = datetime.utcnow()

            self._event_bus.publish(PositionReduced(
                position=position,
                reduced_quantity=fill.quantity,
                realized_pnl=pnl
            ))

    async def _create_stop_loss_order(self, position: Position, entry_order: Order) -> None:
        """创建止损单"""
        signal = await self._get_signal(entry_order.signal_id)
        if not signal or not signal.stop_loss:
            return

        stop_order = Order(
            id=str(uuid4()),
            client_order_id=self._generate_client_order_id(),
            instrument=position.instrument,
            side=OrderSide.SELL if position.side == PositionSide.LONG else OrderSide.BUY,
            type=OrderType.STOP_MARKET,
            time_in_force=TimeInForce.GTC,
            quantity=position.quantity,
            stop_price=signal.stop_loss,
            state=OrderState.PENDING_NEW,
            parent_order_id=entry_order.id,
            signal_id=signal.id,
            strategy=signal.strategy,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow()
        )

        # 提交止损单
        result = await self._broker.submit_order(stop_order)
        if result.success:
            position.stop_loss_order_id = stop_order.id
            await self._storage.save_position(position)
            await self._storage.save_order(stop_order)
```

---

# 第七部分：应用引擎

## 7.1 引擎概述

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                              应用引擎全景                                         │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│  引擎是系统的"发动机"，负责编排领域服务完成具体用例                               │
│                                                                                  │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │                         共享核心 (Domain Core)                          │   │
│  │  ┌─────────────┐ ┌─────────────┐ ┌─────────────┐ ┌─────────────┐      │   │
│  │  │AnalysisService│StrategyService│ RiskService │ExecutionService      │   │
│  │  └─────────────┘ └─────────────┘ └─────────────┘ └─────────────┘      │   │
│  └─────────────────────────────────────────────────────────────────────────┘   │
│                                    ▲                                            │
│                                    │ 调用                                       │
│                                    │                                            │
│  ┌─────────────────────────────────┼───────────────────────────────────────┐   │
│  │                                 │                                        │   │
│  │  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐    │   │
│  │  │TradingEngine│  │BacktestEngine│  │ PaperEngine │  │OptimizeEngine│    │   │
│  │  │   实盘引擎   │  │   回测引擎   │  │   模拟引擎   │  │   优化引擎   │    │   │
│  │  └─────────────┘  └─────────────┘  └─────────────┘  └─────────────┘    │   │
│  │                                                                          │   │
│  │  区别:                                                                   │   │
│  │  · TradingEngine: 真实交易所、实时数据、真实资金                          │   │
│  │  · BacktestEngine: 历史数据、模拟交易所、快速回放                         │   │
│  │  · PaperEngine: 实时数据、模拟交易所、模拟资金                            │   │
│  │  · OptimizeEngine: 参数优化、并行回测、结果评估                           │   │
│  │                                                                          │   │
│  └──────────────────────────────────────────────────────────────────────────┘   │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

## 7.2 引擎基类

```python
from abc import ABC, abstractmethod
from enum import Enum


class EngineMode(Enum):
    """引擎模式"""
    LIVE = "live"          # 实盘
    PAPER = "paper"        # 模拟盘
    BACKTEST = "backtest"  # 回测


class EngineState(Enum):
    """引擎状态"""
    CREATED = "created"
    INITIALIZING = "initializing"
    READY = "ready"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPING = "stopping"
    STOPPED = "stopped"
    ERROR = "error"


class IEngine(ABC):
    """引擎基类接口"""

    @property
    @abstractmethod
    def mode(self) -> EngineMode:
        """引擎模式"""
        pass

    @property
    @abstractmethod
    def state(self) -> EngineState:
        """引擎状态"""
        pass

    @abstractmethod
    async def initialize(self) -> None:
        """
        初始化引擎

        职责:
        1. 加载配置
        2. 创建/注入依赖组件
        3. 建立连接 (交易所/数据源)
        4. 恢复状态 (如有)
        5. 填充历史数据
        """
        pass

    @abstractmethod
    async def start(self) -> None:
        """
        启动引擎

        职责:
        1. 启动数据订阅
        2. 启动事件循环
        3. 开始处理数据
        """
        pass

    @abstractmethod
    async def stop(self, reason: str = None) -> None:
        """
        停止引擎

        职责:
        1. 停止接收新数据
        2. 等待进行中的任务完成
        3. 保存状态
        4. 关闭连接
        """
        pass

    @abstractmethod
    async def pause(self) -> None:
        """暂停引擎 (保持监控，停止交易)"""
        pass

    @abstractmethod
    async def resume(self) -> None:
        """恢复引擎"""
        pass


class BaseEngine(IEngine):
    """引擎基类实现"""

    def __init__(
        self,
        config: EngineConfig,
        analysis_service: IAnalysisService,
        strategy_service: IStrategyService,
        risk_service: IRiskService,
        execution_service: IExecutionService,
        event_bus: IEventBusPort
    ):
        self._config = config
        self._analysis_service = analysis_service
        self._strategy_service = strategy_service
        self._risk_service = risk_service
        self._execution_service = execution_service
        self._event_bus = event_bus

        self._state = EngineState.CREATED
        self._start_time: datetime = None
        self._stop_time: datetime = None

    @property
    def state(self) -> EngineState:
        return self._state

    def _set_state(self, new_state: EngineState) -> None:
        """设置状态并发布事件"""
        old_state = self._state
        self._state = new_state

        self._event_bus.publish(EngineStateChanged(
            old_state=old_state,
            new_state=new_state
        ))
```

## 7.3 TradingEngine - 实盘引擎

### 7.3.1 职责定义

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                          TradingEngine 职责                                      │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│  职责:                                                                           │
│  ─────────────────────────────────────────────────────────────────────────────  │
│  1. 编排实盘交易的完整生命周期                                                    │
│  2. 管理真实交易所连接                                                           │
│  3. 处理实时市场数据                                                             │
│  4. 执行真实交易                                                                 │
│  5. 维护系统状态和恢复                                                           │
│                                                                                  │
│  不负责:                                                                         │
│  ─────────────────────────────────────────────────────────────────────────────  │
│  · 市场分析逻辑 (由 AnalysisService 负责)                                        │
│  · 信号生成逻辑 (由 StrategyService 负责)                                        │
│  · 风险评估逻辑 (由 RiskService 负责)                                            │
│  · 订单执行逻辑 (由 ExecutionService 负责)                                       │
│                                                                                  │
│  引擎只负责"组装"和"驱动"，不包含任何业务逻辑                                    │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

### 7.3.2 实现设计

```python
class TradingEngine(BaseEngine):
    """实盘交易引擎"""

    def __init__(
        self,
        config: TradingEngineConfig,
        # 领域服务
        analysis_service: IAnalysisService,
        strategy_service: IStrategyService,
        risk_service: IRiskService,
        execution_service: IExecutionService,
        # 端口适配器
        broker: IBrokerPort,
        market_data: IMarketDataSourcePort,
        storage: IStoragePort,
        notification: INotificationPort,
        event_bus: IEventBusPort
    ):
        super().__init__(
            config, analysis_service, strategy_service,
            risk_service, execution_service, event_bus
        )

        self._broker = broker
        self._market_data = market_data
        self._storage = storage
        self._notification = notification

        # 运行时状态
        self._instruments: List[Instrument] = []
        self._subscriptions: Dict[str, List[DataType]] = {}

    @property
    def mode(self) -> EngineMode:
        return EngineMode.LIVE

    async def initialize(self) -> None:
        """初始化实盘引擎"""
        self._set_state(EngineState.INITIALIZING)

        try:
            # 1. 加载交易品种配置
            self._instruments = self._config.instruments

            # 2. 连接交易所
            await self._connect_broker()

            # 3. 恢复状态
            await self._restore_state()

            # 4. 对账
            await self._reconcile()

            # 5. 填充历史数据
            await self._warmup_data()

            # 6. 发布初始化完成事件
            self._event_bus.publish(SystemStarted(
                mode=self.mode.value,
                config=self._config.to_dict()
            ))

            self._set_state(EngineState.READY)

        except Exception as e:
            self._set_state(EngineState.ERROR)
            await self._notification.alert(Alert(
                level=NotificationLevel.CRITICAL,
                title="Engine initialization failed",
                message=str(e)
            ))
            raise

    async def start(self) -> None:
        """启动实盘引擎"""
        if self._state != EngineState.READY:
            raise RuntimeError(f"Cannot start engine in state: {self._state}")

        self._set_state(EngineState.RUNNING)
        self._start_time = datetime.utcnow()

        # 1. 订阅市场数据
        for instrument in self._instruments:
            await self._subscribe_market_data(instrument)

        # 2. 启动定时任务
        self._start_scheduled_tasks()

        # 3. 通知启动成功
        await self._notification.notify(
            NotificationLevel.INFO,
            "Trading Engine Started",
            f"Started at {self._start_time}, instruments: {len(self._instruments)}"
        )

    async def stop(self, reason: str = None) -> None:
        """停止实盘引擎"""
        self._set_state(EngineState.STOPPING)

        # 1. 取消所有订阅
        for instrument in self._instruments:
            await self._market_data.unsubscribe(instrument)

        # 2. 等待进行中的订单
        await self._wait_pending_orders()

        # 3. 保存状态
        await self._save_state()

        # 4. 断开连接
        await self._disconnect_broker()

        # 5. 发布停止事件
        self._event_bus.publish(SystemStopped(reason=reason or "Normal shutdown"))

        self._set_state(EngineState.STOPPED)
        self._stop_time = datetime.utcnow()

    async def _connect_broker(self) -> None:
        """连接交易所"""
        # 等待连接就绪
        max_retries = 5
        for i in range(max_retries):
            if self._broker.is_connected():
                return
            await asyncio.sleep(2 ** i)  # 指数退避

        raise ConnectionError("Failed to connect to broker")

    async def _restore_state(self) -> None:
        """恢复状态"""
        # 1. 恢复 InFlightOrders
        inflight_orders = await self._storage.load_state("inflight_orders")
        if inflight_orders:
            for order in inflight_orders:
                await self._execution_service.recover_inflight_order(order)

        # 2. 恢复分析上下文
        for instrument in self._instruments:
            context = await self._storage.load_state(f"analysis_context:{instrument.id}")
            if context:
                self._analysis_service.restore_context(instrument, context)

    async def _reconcile(self) -> None:
        """对账 - 确保本地状态与交易所一致"""
        for instrument in self._instruments:
            # 获取交易所持仓
            exchange_position = await self._broker.get_position(instrument)

            # 获取本地持仓
            local_position = self._execution_service.get_position(instrument)

            # 比对
            if not self._positions_match(exchange_position, local_position):
                # 记录差异
                self._event_bus.publish(ReconciliationCompleted(
                    exchange=instrument.exchange,
                    result=ReconciliationResult.MISMATCH,
                    discrepancies=[{
                        "instrument": instrument.id,
                        "exchange": exchange_position,
                        "local": local_position
                    }]
                ))

                # 以交易所为准更新本地
                await self._execution_service.sync_position(instrument, exchange_position)

    async def _warmup_data(self) -> None:
        """预热数据 - 填充历史K线"""
        for instrument in self._instruments:
            for timeframe in self._config.timeframes:
                candles = await self._market_data.get_candles(
                    instrument=instrument,
                    timeframe=timeframe,
                    limit=self._config.warmup_bars
                )

                # 填充分析服务
                self._analysis_service.warmup(instrument, timeframe, candles)

    async def _subscribe_market_data(self, instrument: Instrument) -> None:
        """订阅市场数据"""
        data_types = [DataType.CANDLE, DataType.TICKER]

        await self._market_data.subscribe(instrument, data_types)

        self._subscriptions[instrument.id] = data_types

    def _start_scheduled_tasks(self) -> None:
        """启动定时任务"""
        # 1. 心跳检查 (每秒)
        asyncio.create_task(self._heartbeat_loop())

        # 2. 定期对账 (每小时)
        asyncio.create_task(self._reconciliation_loop())

        # 3. 健康检查 (每分钟)
        asyncio.create_task(self._health_check_loop())

    async def _heartbeat_loop(self) -> None:
        """心跳循环"""
        while self._state == EngineState.RUNNING:
            # 检查连接状态
            if not self._broker.is_connected():
                self._event_bus.publish(ConnectionLost(
                    exchange=self._config.exchange,
                    reason="Heartbeat failed"
                ))

            await asyncio.sleep(1)

    # ==================== 数据处理入口 ====================

    async def on_candle(self, instrument: Instrument, timeframe: str,
                        candle: Candle) -> None:
        """
        K线数据入口 - 由 MarketDataAdapter 调用

        这是整个交易流程的起点
        """
        if self._state != EngineState.RUNNING:
            return

        # 交给分析服务处理
        # 后续流程由事件驱动自动进行:
        # CandleClosed → AnalysisService → MarketAnalyzed
        # → StrategyService → SignalGenerated
        # → RiskService → SignalApproved/Rejected
        # → ExecutionService → OrderCreated/Filled
        self._analysis_service.analyze(instrument, candle)

    async def on_ticker(self, instrument: Instrument, ticker: Ticker) -> None:
        """实时行情入口"""
        if self._state != EngineState.RUNNING:
            return

        # 更新持仓盈亏
        self._execution_service.update_price(instrument, ticker.last)

    async def on_order_update(self, order_update: OrderUpdate) -> None:
        """订单更新入口 - 由 BrokerAdapter 调用"""
        self._event_bus.publish(order_update)
```

## 7.4 BacktestEngine - 回测引擎

### 7.4.1 职责定义

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                          BacktestEngine 职责                                     │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│  职责:                                                                           │
│  ─────────────────────────────────────────────────────────────────────────────  │
│  1. 加载和回放历史数据                                                           │
│  2. 模拟交易所行为                                                               │
│  3. 模拟订单撮合                                                                 │
│  4. 计算回测绩效                                                                 │
│  5. 生成回测报告                                                                 │
│                                                                                  │
│  关键设计:                                                                       │
│  ─────────────────────────────────────────────────────────────────────────────  │
│  · 使用与实盘相同的 Domain Services                                              │
│  · 替换 Adapters: SimulatedBroker, HistoricalDataSource                         │
│  · 时间由引擎控制，非实时                                                        │
│  · 支持多种回放速度                                                              │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

### 7.4.2 实现设计

```python
class BacktestEngine(BaseEngine):
    """回测引擎"""

    def __init__(
        self,
        config: BacktestConfig,
        # 领域服务 (与实盘共享)
        analysis_service: IAnalysisService,
        strategy_service: IStrategyService,
        risk_service: IRiskService,
        execution_service: IExecutionService,
        # 回测专用适配器
        simulated_broker: SimulatedBroker,
        historical_data: HistoricalDataSource,
        event_bus: IEventBusPort
    ):
        super().__init__(
            config, analysis_service, strategy_service,
            risk_service, execution_service, event_bus
        )

        self._simulated_broker = simulated_broker
        self._historical_data = historical_data

        # 回测配置
        self._start_date = config.start_date
        self._end_date = config.end_date
        self._initial_capital = config.initial_capital

        # 回测状态
        self._current_time: datetime = None
        self._equity_curve: List[EquityPoint] = []
        self._trades: List[Trade] = []

    @property
    def mode(self) -> EngineMode:
        return EngineMode.BACKTEST

    async def initialize(self) -> None:
        """初始化回测引擎"""
        self._set_state(EngineState.INITIALIZING)

        # 1. 初始化模拟账户
        self._simulated_broker.initialize(
            initial_capital=self._initial_capital,
            leverage=self._config.leverage
        )

        # 2. 加载历史数据
        await self._load_historical_data()

        # 3. 预热指标
        await self._warmup()

        self._set_state(EngineState.READY)

    async def run(self) -> BacktestResult:
        """
        运行回测

        返回: 回测结果
        """
        if self._state != EngineState.READY:
            raise RuntimeError(f"Cannot run backtest in state: {self._state}")

        self._set_state(EngineState.RUNNING)
        self._current_time = self._start_date

        try:
            # 主回测循环
            async for bar in self._historical_data.iterate_bars(
                start=self._start_date,
                end=self._end_date,
                timeframe=self._config.primary_timeframe
            ):
                await self._process_bar(bar)

            # 回测完成
            self._set_state(EngineState.STOPPED)

            # 生成报告
            return self._generate_result()

        except Exception as e:
            self._set_state(EngineState.ERROR)
            raise

    async def _process_bar(self, bar: HistoricalBar) -> None:
        """处理单根K线"""
        self._current_time = bar.timestamp

        # 1. 更新模拟交易所时间
        self._simulated_broker.set_time(bar.timestamp)

        # 2. 更新价格 (用于止损检查)
        self._simulated_broker.update_price(bar.instrument, bar.candle)

        # 3. 检查止损/止盈触发
        await self._simulated_broker.check_stop_orders(bar.candle)

        # 4. 处理K线 (触发分析和信号)
        self._analysis_service.analyze(bar.instrument, bar.candle)

        # 5. 处理待执行订单
        await self._simulated_broker.process_pending_orders(bar.candle)

        # 6. 记录权益曲线
        self._record_equity()

    def _record_equity(self) -> None:
        """记录权益"""
        equity = self._simulated_broker.get_equity()
        self._equity_curve.append(EquityPoint(
            timestamp=self._current_time,
            equity=equity,
            cash=self._simulated_broker.get_cash(),
            position_value=self._simulated_broker.get_position_value()
        ))

    def _generate_result(self) -> BacktestResult:
        """生成回测结果"""
        trades = self._execution_service.get_all_trades()

        return BacktestResult(
            # 基本信息
            start_date=self._start_date,
            end_date=self._end_date,
            initial_capital=self._initial_capital,
            final_equity=self._equity_curve[-1].equity if self._equity_curve else self._initial_capital,

            # 收益指标
            total_return=self._calculate_total_return(),
            annualized_return=self._calculate_annualized_return(),
            sharpe_ratio=self._calculate_sharpe_ratio(),
            sortino_ratio=self._calculate_sortino_ratio(),
            calmar_ratio=self._calculate_calmar_ratio(),

            # 风险指标
            max_drawdown=self._calculate_max_drawdown(),
            max_drawdown_duration=self._calculate_max_dd_duration(),
            volatility=self._calculate_volatility(),
            var_95=self._calculate_var(0.95),

            # 交易统计
            total_trades=len(trades),
            winning_trades=len([t for t in trades if t.net_pnl > 0]),
            losing_trades=len([t for t in trades if t.net_pnl < 0]),
            win_rate=self._calculate_win_rate(trades),
            profit_factor=self._calculate_profit_factor(trades),
            avg_win=self._calculate_avg_win(trades),
            avg_loss=self._calculate_avg_loss(trades),
            avg_holding_time=self._calculate_avg_holding_time(trades),

            # 详细数据
            equity_curve=self._equity_curve,
            trades=trades,
            monthly_returns=self._calculate_monthly_returns()
        )


@dataclass
class BacktestResult:
    """回测结果"""

    # 基本信息
    start_date: datetime
    end_date: datetime
    initial_capital: Decimal
    final_equity: Decimal

    # 收益指标
    total_return: Decimal
    annualized_return: Decimal
    sharpe_ratio: Decimal
    sortino_ratio: Decimal
    calmar_ratio: Decimal

    # 风险指标
    max_drawdown: Decimal
    max_drawdown_duration: timedelta
    volatility: Decimal
    var_95: Decimal

    # 交易统计
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate: Decimal
    profit_factor: Decimal
    avg_win: Decimal
    avg_loss: Decimal
    avg_holding_time: timedelta

    # 详细数据
    equity_curve: List[EquityPoint]
    trades: List[Trade]
    monthly_returns: Dict[str, Decimal]

    def to_report(self) -> str:
        """生成文本报告"""
        return f"""
╔══════════════════════════════════════════════════════════════════╗
║                       回测报告                                    ║
╠══════════════════════════════════════════════════════════════════╣
║  回测区间: {self.start_date.date()} ~ {self.end_date.date()}
║  初始资金: {self.initial_capital:,.2f}
║  最终权益: {self.final_equity:,.2f}
╠══════════════════════════════════════════════════════════════════╣
║  收益指标                                                         ║
║  ───────────────────────────────────────────────────────────────  ║
║  总收益率:     {self.total_return:.2%}
║  年化收益:     {self.annualized_return:.2%}
║  夏普比率:     {self.sharpe_ratio:.2f}
║  索提诺比率:   {self.sortino_ratio:.2f}
║  卡尔玛比率:   {self.calmar_ratio:.2f}
╠══════════════════════════════════════════════════════════════════╣
║  风险指标                                                         ║
║  ───────────────────────────────────────────────────────────────  ║
║  最大回撤:     {self.max_drawdown:.2%}
║  回撤持续:     {self.max_drawdown_duration.days} 天
║  波动率:       {self.volatility:.2%}
║  95% VaR:      {self.var_95:.2%}
╠══════════════════════════════════════════════════════════════════╣
║  交易统计                                                         ║
║  ───────────────────────────────────────────────────────────────  ║
║  总交易次数:   {self.total_trades}
║  盈利次数:     {self.winning_trades}
║  亏损次数:     {self.losing_trades}
║  胜率:         {self.win_rate:.2%}
║  盈亏比:       {self.profit_factor:.2f}
║  平均盈利:     {self.avg_win:,.2f}
║  平均亏损:     {self.avg_loss:,.2f}
║  平均持仓:     {self.avg_holding_time}
╚══════════════════════════════════════════════════════════════════╝
        """
```

## 7.5 SimulatedBroker - 模拟交易所

```python
class SimulatedBroker(IBrokerPort):
    """
    模拟交易所

    用于回测和模拟交易，实现与真实交易所相同的接口
    """

    def __init__(self, config: SimulatedBrokerConfig):
        self._config = config

        # 账户状态
        self._cash: Decimal = Decimal("0")
        self._positions: Dict[str, Position] = {}

        # 订单簿
        self._orders: Dict[str, Order] = {}
        self._pending_orders: List[Order] = []

        # 时间
        self._current_time: datetime = None

        # 费率
        self._maker_fee = config.maker_fee  # 0.02%
        self._taker_fee = config.taker_fee  # 0.04%
        self._slippage = config.slippage    # 滑点

    def initialize(self, initial_capital: Decimal, leverage: int = 1) -> None:
        """初始化账户"""
        self._cash = initial_capital
        self._leverage = leverage
        self._positions.clear()
        self._orders.clear()

    def set_time(self, timestamp: datetime) -> None:
        """设置当前时间"""
        self._current_time = timestamp

    async def submit_order(self, order: Order) -> OrderResult:
        """提交订单"""

        # 验证订单
        validation = self._validate_order(order)
        if not validation.valid:
            return OrderResult(success=False, error=validation.reason)

        # 生成交易所订单ID
        order.exchange_order_id = f"SIM-{uuid4().hex[:8]}"
        order.state = OrderState.ACCEPTED
        order.submitted_at = self._current_time

        # 市价单立即成交
        if order.type == OrderType.MARKET:
            await self._execute_market_order(order)

        # 限价单进入待成交队列
        elif order.type == OrderType.LIMIT:
            self._pending_orders.append(order)

        # 止损单进入待触发队列
        elif order.type in (OrderType.STOP_MARKET, OrderType.STOP_LIMIT):
            self._pending_orders.append(order)

        self._orders[order.id] = order

        return OrderResult(
            success=True,
            exchange_order_id=order.exchange_order_id
        )

    async def _execute_market_order(self, order: Order) -> None:
        """执行市价单"""
        # 获取当前价格
        current_price = self._get_current_price(order.instrument)

        # 计算滑点
        if order.side == OrderSide.BUY:
            fill_price = current_price * (1 + self._slippage)
        else:
            fill_price = current_price * (1 - self._slippage)

        # 创建成交
        fill = Fill(
            id=f"FILL-{uuid4().hex[:8]}",
            order_id=order.id,
            instrument=order.instrument,
            side=order.side,
            price=fill_price,
            quantity=order.quantity,
            fee=fill_price * order.quantity * self._taker_fee,
            fee_asset=order.instrument.quote_asset,
            liquidity=Liquidity.TAKER,
            timestamp=self._current_time
        )

        # 更新订单状态
        order.state = OrderState.FILLED
        order.filled_quantity = order.quantity
        order.avg_fill_price = fill_price
        order.filled_at = self._current_time

        # 更新账户
        self._update_account(order, fill)

        # 发布成交事件
        self._event_bus.publish(OrderFilled(order=order, fill=fill))

    async def check_stop_orders(self, candle: Candle) -> None:
        """检查止损单是否触发"""
        triggered = []

        for order in self._pending_orders:
            if order.type not in (OrderType.STOP_MARKET, OrderType.STOP_LIMIT):
                continue

            # 检查是否触发
            if order.side == OrderSide.SELL:  # 多单止损
                if candle.low <= order.stop_price:
                    triggered.append(order)

            else:  # 空单止损
                if candle.high >= order.stop_price:
                    triggered.append(order)

        # 执行触发的订单
        for order in triggered:
            self._pending_orders.remove(order)

            if order.type == OrderType.STOP_MARKET:
                await self._execute_market_order(order)

    async def process_pending_orders(self, candle: Candle) -> None:
        """处理限价单"""
        filled = []

        for order in self._pending_orders:
            if order.type != OrderType.LIMIT:
                continue

            # 检查是否成交
            if order.side == OrderSide.BUY:
                if candle.low <= order.price:
                    await self._execute_limit_order(order, order.price)
                    filled.append(order)

            else:
                if candle.high >= order.price:
                    await self._execute_limit_order(order, order.price)
                    filled.append(order)

        for order in filled:
            self._pending_orders.remove(order)

    def get_equity(self) -> Decimal:
        """获取总权益"""
        position_value = sum(
            p.quantity * p.current_price
            for p in self._positions.values()
            if p.is_open
        )
        unrealized_pnl = sum(
            p.unrealized_pnl
            for p in self._positions.values()
            if p.is_open
        )
        return self._cash + unrealized_pnl

    def get_cash(self) -> Decimal:
        """获取现金"""
        return self._cash

    def _update_account(self, order: Order, fill: Fill) -> None:
        """更新账户状态"""
        cost = fill.price * fill.quantity + fill.fee

        if order.side == OrderSide.BUY:
            self._cash -= cost
        else:
            self._cash += fill.price * fill.quantity - fill.fee
```

## 7.6 PaperEngine - 模拟盘引擎

```python
class PaperEngine(TradingEngine):
    """
    模拟盘引擎

    特点:
    - 使用实时市场数据
    - 使用模拟交易所执行
    - 适合策略验证和练习
    """

    def __init__(
        self,
        config: PaperEngineConfig,
        # 领域服务
        analysis_service: IAnalysisService,
        strategy_service: IStrategyService,
        risk_service: IRiskService,
        execution_service: IExecutionService,
        # 实时数据 + 模拟交易
        market_data: IMarketDataSourcePort,  # 真实数据源
        simulated_broker: SimulatedBroker,   # 模拟交易所
        storage: IStoragePort,
        event_bus: IEventBusPort
    ):
        super().__init__(
            config,
            analysis_service,
            strategy_service,
            risk_service,
            execution_service,
            simulated_broker,  # 使用模拟交易所
            market_data,       # 使用真实数据
            storage,
            None,  # 模拟盘不需要通知
            event_bus
        )

        self._simulated_broker = simulated_broker

    @property
    def mode(self) -> EngineMode:
        return EngineMode.PAPER

    async def initialize(self) -> None:
        """初始化模拟盘"""
        self._set_state(EngineState.INITIALIZING)

        # 初始化模拟账户
        self._simulated_broker.initialize(
            initial_capital=self._config.initial_capital,
            leverage=self._config.leverage
        )

        # 其余与实盘相同
        await self._warmup_data()

        self._set_state(EngineState.READY)

    async def on_ticker(self, instrument: Instrument, ticker: Ticker) -> None:
        """处理实时行情"""
        # 更新模拟交易所价格
        self._simulated_broker.update_price(instrument, ticker.last)

        # 检查止损/止盈
        await self._simulated_broker.check_stop_orders_by_price(
            instrument, ticker.last
        )

        # 更新持仓盈亏
        self._execution_service.update_price(instrument, ticker.last)
```

---

# 第八部分：目录结构

## 8.1 整体结构

```
z-trade/
├── src/
│   ├── domain/                    # 领域层 (纯业务逻辑，无外部依赖)
│   │   ├── __init__.py
│   │   ├── models/               # 领域模型
│   │   │   ├── __init__.py
│   │   │   ├── instrument.py     # Instrument (交易标的)
│   │   │   ├── candle.py         # Candle, Ticker, OrderBook
│   │   │   ├── market_state.py   # MarketState, MarketRegime
│   │   │   ├── order.py          # Order, OrderState, OrderType
│   │   │   ├── position.py       # Position, PositionState
│   │   │   ├── trade.py          # Trade, Fill
│   │   │   ├── account.py        # Account, Balance
│   │   │   ├── signal.py         # Signal, SignalDirection
│   │   │   ├── decision.py       # Decision
│   │   │   └── analysis.py       # Analysis, StructureAnalysis
│   │   │
│   │   ├── events/               # 领域事件
│   │   │   ├── __init__.py
│   │   │   ├── base.py           # DomainEvent 基类
│   │   │   ├── market_events.py  # CandleClosed, TickerUpdated
│   │   │   ├── analysis_events.py # MarketAnalyzed, SegmentChanged
│   │   │   ├── signal_events.py  # SignalGenerated, SignalApproved
│   │   │   ├── order_events.py   # OrderCreated, OrderFilled
│   │   │   ├── position_events.py # PositionOpened, PositionClosed
│   │   │   ├── risk_events.py    # RiskLimitBreached, CircuitBreakerTriggered
│   │   │   └── system_events.py  # SystemStarted, ConnectionLost
│   │   │
│   │   ├── services/             # 领域服务
│   │   │   ├── __init__.py
│   │   │   ├── analysis/         # 分析服务
│   │   │   │   ├── __init__.py
│   │   │   │   ├── service.py    # AnalysisService
│   │   │   │   ├── context.py    # AnalysisContext
│   │   │   │   ├── classifiers/  # 行情分类器 (可插拔)
│   │   │   │   │   ├── __init__.py
│   │   │   │   │   ├── interface.py   # IClassifier
│   │   │   │   │   └── adx_atr_classifier.py
│   │   │   │   ├── analyzers/    # 结构分析器 (可插拔)
│   │   │   │   │   ├── __init__.py
│   │   │   │   │   ├── interface.py   # IStructureAnalyzer
│   │   │   │   │   └── pivot_analyzer.py
│   │   │   │   └── detectors/    # 段落检测器 (可插拔)
│   │   │   │       ├── __init__.py
│   │   │   │       ├── interface.py   # ISegmentDetector
│   │   │   │       └── segment_detector.py
│   │   │   │
│   │   │   ├── strategy/         # 策略服务
│   │   │   │   ├── __init__.py
│   │   │   │   ├── service.py    # StrategyService
│   │   │   │   ├── interface.py  # IStrategy
│   │   │   │   └── strategies/   # 策略实现 (可插拔)
│   │   │   │       ├── __init__.py
│   │   │   │       ├── anti_logic_a.py
│   │   │   │       └── trend_following.py
│   │   │   │
│   │   │   ├── risk/             # 风控服务
│   │   │   │   ├── __init__.py
│   │   │   │   ├── service.py    # RiskService
│   │   │   │   ├── context.py    # RiskContext
│   │   │   │   ├── gates/        # 风控门 (可插拔)
│   │   │   │   │   ├── __init__.py
│   │   │   │   │   ├── interface.py   # IRiskGate
│   │   │   │   │   ├── system_gate.py
│   │   │   │   │   ├── account_gate.py
│   │   │   │   │   ├── position_gate.py
│   │   │   │   │   └── signal_gate.py
│   │   │   │   └── sizers/       # 仓位计算器 (可插拔)
│   │   │   │       ├── __init__.py
│   │   │   │       ├── interface.py   # IPositionSizer
│   │   │   │       └── fixed_risk_sizer.py
│   │   │   │
│   │   │   └── execution/        # 执行服务
│   │   │       ├── __init__.py
│   │   │       ├── service.py    # ExecutionService
│   │   │       └── inflight.py   # InFlightOrder
│   │   │
│   │   └── ports/                # 端口定义 (接口)
│   │       ├── __init__.py
│   │       ├── input/            # 输入端口
│   │       │   ├── __init__.py
│   │       │   ├── market_data_port.py  # IMarketDataPort
│   │       │   ├── account_data_port.py # IAccountDataPort
│   │       │   ├── command_port.py      # ICommandPort
│   │       │   └── time_port.py         # ITimePort
│   │       └── output/           # 输出端口
│   │           ├── __init__.py
│   │           ├── broker_port.py       # IBrokerPort
│   │           ├── market_source_port.py # IMarketDataSourcePort
│   │           ├── storage_port.py      # IStoragePort
│   │           ├── notification_port.py # INotificationPort
│   │           └── event_bus_port.py    # IEventBusPort
│   │
│   ├── application/              # 应用层 (编排领域服务)
│   │   ├── __init__.py
│   │   ├── engines/              # 应用引擎
│   │   │   ├── __init__.py
│   │   │   ├── base.py           # IEngine, BaseEngine
│   │   │   ├── trading_engine.py # TradingEngine (实盘)
│   │   │   ├── backtest_engine.py # BacktestEngine (回测)
│   │   │   ├── paper_engine.py   # PaperEngine (模拟)
│   │   │   └── optimize_engine.py # OptimizeEngine (优化)
│   │   │
│   │   ├── commands/             # 命令处理
│   │   │   ├── __init__.py
│   │   │   ├── start_command.py
│   │   │   ├── stop_command.py
│   │   │   └── emergency_command.py
│   │   │
│   │   └── factories/            # 工厂
│   │       ├── __init__.py
│   │       ├── engine_factory.py # 创建引擎
│   │       └── service_factory.py # 创建服务
│   │
│   ├── adapters/                 # 适配器层 (外部系统对接)
│   │   ├── __init__.py
│   │   │
│   │   ├── driving/              # 驱动适配器 (输入)
│   │   │   ├── __init__.py
│   │   │   ├── clock/            # 时钟驱动
│   │   │   │   ├── __init__.py
│   │   │   │   └── clock_adapter.py
│   │   │   ├── websocket/        # WebSocket 驱动
│   │   │   │   ├── __init__.py
│   │   │   │   └── ws_adapter.py
│   │   │   ├── rest/             # REST API 驱动
│   │   │   │   ├── __init__.py
│   │   │   │   └── api_adapter.py
│   │   │   └── cli/              # CLI 驱动
│   │   │       ├── __init__.py
│   │   │       └── cli_adapter.py
│   │   │
│   │   └── driven/               # 被驱动适配器 (输出)
│   │       ├── __init__.py
│   │       │
│   │       ├── brokers/          # 交易所适配器
│   │       │   ├── __init__.py
│   │       │   ├── base.py       # BaseBrokerAdapter
│   │       │   ├── binance/      # Binance 适配器
│   │       │   │   ├── __init__.py
│   │       │   │   ├── broker.py
│   │       │   │   ├── market_data.py
│   │       │   │   └── mapper.py # 数据映射
│   │       │   ├── okx/          # OKX 适配器
│   │       │   │   ├── __init__.py
│   │       │   │   ├── broker.py
│   │       │   │   ├── market_data.py
│   │       │   │   └── mapper.py
│   │       │   └── simulated/    # 模拟交易所
│   │       │       ├── __init__.py
│   │       │       └── simulated_broker.py
│   │       │
│   │       ├── storage/          # 存储适配器
│   │       │   ├── __init__.py
│   │       │   ├── sqlite/
│   │       │   │   ├── __init__.py
│   │       │   │   └── sqlite_storage.py
│   │       │   └── memory/
│   │       │       ├── __init__.py
│   │       │       └── memory_storage.py
│   │       │
│   │       ├── notification/     # 通知适配器
│   │       │   ├── __init__.py
│   │       │   ├── telegram/
│   │       │   │   ├── __init__.py
│   │       │   │   └── telegram_notifier.py
│   │       │   └── webhook/
│   │       │       ├── __init__.py
│   │       │       └── webhook_notifier.py
│   │       │
│   │       └── event_bus/        # 事件总线适配器
│   │           ├── __init__.py
│   │           └── memory_event_bus.py
│   │
│   ├── config/                   # 配置
│   │   ├── __init__.py
│   │   ├── settings.py           # 配置加载
│   │   ├── logging.py            # 日志配置
│   │   └── defaults/             # 默认配置
│   │       ├── trading.yaml
│   │       ├── risk.yaml
│   │       └── instruments.yaml
│   │
│   ├── utils/                    # 工具类
│   │   ├── __init__.py
│   │   ├── indicators/           # 技术指标
│   │   │   ├── __init__.py
│   │   │   ├── trend.py          # EMA, SMA, ADX
│   │   │   ├── volatility.py     # ATR, Bollinger
│   │   │   ├── momentum.py       # RSI, MACD
│   │   │   └── volume.py         # Volume MA, OBV
│   │   ├── time.py               # 时间工具
│   │   └── decimal.py            # Decimal 工具
│   │
│   └── main.py                   # 入口
│
├── tests/                        # 测试
│   ├── unit/                     # 单元测试
│   │   ├── domain/
│   │   │   ├── models/
│   │   │   ├── services/
│   │   │   └── events/
│   │   ├── application/
│   │   └── adapters/
│   ├── integration/              # 集成测试
│   └── e2e/                      # 端到端测试
│
├── scripts/                      # 脚本
│   ├── backtest.py              # 运行回测
│   ├── optimize.py              # 参数优化
│   └── analyze.py               # 分析工具
│
├── data/                         # 数据目录
│   ├── historical/              # 历史数据
│   ├── state/                   # 状态存储
│   └── logs/                    # 日志
│
├── config/                       # 配置文件
│   ├── config.yaml              # 主配置
│   ├── instruments.yaml         # 品种配置
│   └── strategies.yaml          # 策略配置
│
├── docs/                         # 文档
│   ├── architecture.md          # 架构文档
│   ├── api.md                   # API 文档
│   └── trading.md               # 交易文档
│
├── requirements.txt
├── setup.py
└── README.md
```

## 8.2 依赖关系

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                              模块依赖关系                                         │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│                         ┌────────────────────┐                                  │
│                         │      main.py       │                                  │
│                         └─────────┬──────────┘                                  │
│                                   │                                             │
│                                   ▼                                             │
│                         ┌────────────────────┐                                  │
│                         │    application/    │                                  │
│                         │     (engines)      │                                  │
│                         └─────────┬──────────┘                                  │
│                                   │                                             │
│                    ┌──────────────┼──────────────┐                              │
│                    │              │              │                              │
│                    ▼              ▼              ▼                              │
│           ┌────────────┐ ┌────────────┐ ┌────────────┐                         │
│           │  domain/   │ │  adapters/ │ │  config/   │                         │
│           │ (services) │ │            │ │            │                         │
│           └─────┬──────┘ └──────┬─────┘ └────────────┘                         │
│                 │               │                                               │
│                 ▼               │                                               │
│           ┌────────────┐        │                                               │
│           │  domain/   │        │                                               │
│           │  (models)  │◄───────┘                                               │
│           │  (events)  │                                                        │
│           │  (ports)   │                                                        │
│           └────────────┘                                                        │
│                 │                                                               │
│                 ▼                                                               │
│           ┌────────────┐                                                        │
│           │   utils/   │                                                        │
│           └────────────┘                                                        │
│                                                                                  │
│  依赖规则:                                                                       │
│  ─────────────────────────────────────────────────────────────────────────────  │
│  1. domain/ 不依赖任何外部模块                                                   │
│  2. application/ 依赖 domain/，不依赖 adapters/                                  │
│  3. adapters/ 依赖 domain/ (实现端口接口)                                        │
│  4. main.py 负责组装所有组件                                                     │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

## 8.3 关键文件说明

| 文件 | 职责 | 依赖 |
|-----|------|-----|
| `domain/models/*.py` | 定义领域模型 (值对象、实体) | 仅 Python 标准库 |
| `domain/events/*.py` | 定义领域事件 | models |
| `domain/ports/*.py` | 定义端口接口 | models |
| `domain/services/*.py` | 实现领域服务 | models, events, ports |
| `application/engines/*.py` | 编排领域服务 | domain/* |
| `adapters/driven/*.py` | 实现输出端口 | domain/ports |
| `adapters/driving/*.py` | 调用输入端口 | domain/ports |

---

# 第九部分：业务流程

## 9.1 系统启动流程

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                              系统启动流程                                         │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│  ┌─────────────┐                                                                │
│  │   main.py   │                                                                │
│  └──────┬──────┘                                                                │
│         │                                                                        │
│         ▼                                                                        │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │ 1. 加载配置                                                              │   │
│  │    · 读取 config.yaml                                                    │   │
│  │    · 环境变量覆盖                                                         │   │
│  │    · 验证配置完整性                                                       │   │
│  └────────────────────────────────────┬────────────────────────────────────┘   │
│                                       │                                         │
│                                       ▼                                         │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │ 2. 创建基础设施                                                          │   │
│  │    · EventBus (事件总线)                                                 │   │
│  │    · Storage (存储)                                                      │   │
│  │    · Notification (通知)                                                 │   │
│  └────────────────────────────────────┬────────────────────────────────────┘   │
│                                       │                                         │
│                                       ▼                                         │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │ 3. 创建交易所适配器                                                       │   │
│  │    · 根据配置选择交易所 (Binance/OKX)                                     │   │
│  │    · 创建 BrokerAdapter                                                  │   │
│  │    · 创建 MarketDataAdapter                                              │   │
│  └────────────────────────────────────┬────────────────────────────────────┘   │
│                                       │                                         │
│                                       ▼                                         │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │ 4. 创建领域服务                                                          │   │
│  │    · AnalysisService (注入分类器、分析器、检测器)                          │   │
│  │    · StrategyService (注入策略)                                          │   │
│  │    · RiskService (注入风控门、仓位计算器)                                  │   │
│  │    · ExecutionService (注入 Broker)                                       │   │
│  └────────────────────────────────────┬────────────────────────────────────┘   │
│                                       │                                         │
│                                       ▼                                         │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │ 5. 创建引擎                                                               │   │
│  │    · 根据模式选择引擎 (Trading/Paper/Backtest)                            │   │
│  │    · 注入所有服务和适配器                                                  │   │
│  └────────────────────────────────────┬────────────────────────────────────┘   │
│                                       │                                         │
│                                       ▼                                         │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │ 6. 初始化引擎                                                             │   │
│  │    · engine.initialize()                                                  │   │
│  │    · 连接交易所                                                           │   │
│  │    · 恢复状态                                                             │   │
│  │    · 对账                                                                 │   │
│  │    · 预热数据                                                             │   │
│  └────────────────────────────────────┬────────────────────────────────────┘   │
│                                       │                                         │
│                                       ▼                                         │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │ 7. 启动引擎                                                               │   │
│  │    · engine.start()                                                       │   │
│  │    · 订阅市场数据                                                         │   │
│  │    · 启动定时任务                                                         │   │
│  │    · 进入事件循环                                                         │   │
│  └─────────────────────────────────────────────────────────────────────────┘   │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

## 9.2 交易主流程

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                              交易主流程                                           │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │                       外部数据输入                                        │   │
│  │  ┌─────────────┐                                                         │   │
│  │  │ WebSocket   │  K线收盘推送                                            │   │
│  │  │ Adapter     │──────────────────────────────────────────────────┐     │   │
│  │  └─────────────┘                                                   │     │   │
│  └────────────────────────────────────────────────────────────────────┼─────┘   │
│                                                                       │         │
│  ═══════════════════════════════════════════════════════════════════════════   │
│                                                                       │         │
│  ┌────────────────────────────────────────────────────────────────────┼─────┐   │
│  │                      STEP 1: 分析阶段                              │     │   │
│  │                      AnalysisService                               │     │   │
│  │                                                                    │     │   │
│  │  ┌──────────────────┐                                              │     │   │
│  │  │ 输入:            │◄─────────────────────────────────────────────┘     │   │
│  │  │ · Candle (K线)   │                                                    │   │
│  │  └────────┬─────────┘                                                    │   │
│  │           │                                                              │   │
│  │           ▼                                                              │   │
│  │  ┌──────────────────────────────────────────────────────────────────┐   │   │
│  │  │ 处理步骤:                                                        │   │   │
│  │  │ 1. 更新K线缓存                                                   │   │   │
│  │  │ 2. 计算技术指标 (EMA, ADX, ATR, RSI...)                          │   │   │
│  │  │ 3. 行情分类 → MarketRegime (STRONG_TREND/RANGING/...)            │   │   │
│  │  │ 4. 结构分析 → StructureAnalysis (拐点/波段/清晰度)                │   │   │
│  │  │ 5. 段落检测 → SegmentState (A/B/C/反逻辑A)                       │   │   │
│  │  │ 6. 反逻辑A检测 → AntiLogicState                                  │   │   │
│  │  └──────────────────────────────────────────────────────────────────┘   │   │
│  │           │                                                              │   │
│  │           ▼                                                              │   │
│  │  ┌──────────────────┐                                                    │   │
│  │  │ 输出:            │                                                    │   │
│  │  │ · Analysis       │───────┐                                            │   │
│  │  │ · MarketAnalyzed │       │                                            │   │
│  │  │   事件           │       │                                            │   │
│  │  └──────────────────┘       │                                            │   │
│  └─────────────────────────────┼────────────────────────────────────────────┘   │
│                                │                                                │
│                                │ 事件驱动                                       │
│                                ▼                                                │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │                      STEP 2: 策略阶段                                    │   │
│  │                      StrategyService                                     │   │
│  │                                                                          │   │
│  │  ┌──────────────────┐                                                    │   │
│  │  │ 输入:            │                                                    │   │
│  │  │ · Analysis       │                                                    │   │
│  │  │ · Position (现有)│                                                    │   │
│  │  └────────┬─────────┘                                                    │   │
│  │           │                                                              │   │
│  │           ▼                                                              │   │
│  │  ┌──────────────────────────────────────────────────────────────────┐   │   │
│  │  │ 处理步骤:                                                        │   │   │
│  │  │ 1. 检查策略前置条件                                              │   │   │
│  │  │ 2. 无持仓时: 评估入场机会 (should_enter)                         │   │   │
│  │  │    - 检查行情类型是否符合                                        │   │   │
│  │  │    - 检查反逻辑A是否触发                                         │   │   │
│  │  │    - 检查置信度是否足够                                          │   │   │
│  │  │ 3. 有持仓时: 评估出场机会 (should_exit)                          │   │   │
│  │  │    - 检查段落是否变化                                            │   │   │
│  │  │    - 检查持仓时间是否超限                                        │   │   │
│  │  │ 4. 计算入场参数 (entry_price, stop_loss, take_profit)            │   │   │
│  │  │ 5. 生成信号                                                      │   │   │
│  │  └──────────────────────────────────────────────────────────────────┘   │   │
│  │           │                                                              │   │
│  │           ▼                                                              │   │
│  │  ┌──────────────────┐         ┌──────────────────┐                       │   │
│  │  │ 有信号:          │         │ 无信号:          │                       │   │
│  │  │ · Signal         │         │ · 流程结束       │                       │   │
│  │  │ · SignalGenerated│───┐     └──────────────────┘                       │   │
│  │  │   事件           │   │                                                │   │
│  │  └──────────────────┘   │                                                │   │
│  └─────────────────────────┼────────────────────────────────────────────────┘   │
│                            │                                                    │
│                            │ 事件驱动                                           │
│                            ▼                                                    │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │                      STEP 3: 风控阶段                                    │   │
│  │                      RiskService                                         │   │
│  │                                                                          │   │
│  │  ┌──────────────────┐                                                    │   │
│  │  │ 输入:            │                                                    │   │
│  │  │ · Signal         │                                                    │   │
│  │  │ · Account        │                                                    │   │
│  │  │ · Positions      │                                                    │   │
│  │  └────────┬─────────┘                                                    │   │
│  │           │                                                              │   │
│  │           ▼                                                              │   │
│  │  ┌──────────────────────────────────────────────────────────────────┐   │   │
│  │  │ 风控门依次检查:                                                   │   │   │
│  │  │                                                                  │   │   │
│  │  │ Gate 1: SystemGate                                               │   │   │
│  │  │   · 系统是否正常运行 (非暂停/熔断)                                │   │   │
│  │  │   · 交易所连接是否正常                                            │   │   │
│  │  │                                                                  │   │   │
│  │  │ Gate 2: InstrumentGate                                           │   │   │
│  │  │   · 品种是否启用                                                  │   │   │
│  │  │   · 是否在允许交易时间                                            │   │   │
│  │  │                                                                  │   │   │
│  │  │ Gate 3: AccountGate                                              │   │   │
│  │  │   · 日亏损是否达限 (max_daily_loss_percent)                       │   │   │
│  │  │   · 回撤是否达限 (max_drawdown_percent)                           │   │   │
│  │  │   · 连续亏损次数 (max_consecutive_losses)                         │   │   │
│  │  │   · 保证金率是否充足 (min_margin_ratio)                           │   │   │
│  │  │                                                                  │   │   │
│  │  │ Gate 4: PositionGate                                             │   │   │
│  │  │   · 持仓数量是否达限 (max_open_positions)                         │   │   │
│  │  │   · 单品种仓位是否达限 (max_single_position_percent)              │   │   │
│  │  │   · 总敞口是否达限 (max_total_exposure_percent)                   │   │   │
│  │  │                                                                  │   │   │
│  │  │ Gate 5: SignalGate                                               │   │   │
│  │  │   · 信号置信度是否足够 (min_confidence)                           │   │   │
│  │  │   · 盈亏比是否合理 (min_risk_reward_ratio)                        │   │   │
│  │  │   · 信号是否过期                                                  │   │   │
│  │  │   · 是否重复信号                                                  │   │   │
│  │  └──────────────────────────────────────────────────────────────────┘   │   │
│  │           │                                                              │   │
│  │           ▼                                                              │   │
│  │  ┌──────────────────────────────────────────────────────────────────┐   │   │
│  │  │ 仓位计算 (PositionSizer):                                        │   │   │
│  │  │                                                                  │   │   │
│  │  │ quantity = (equity × risk_per_trade) / (entry - stop_loss)       │   │   │
│  │  │                                                                  │   │   │
│  │  │ · 应用 size_hint 系数                                            │   │   │
│  │  │ · 应用最大仓位限制                                                │   │   │
│  │  │ · 精度调整                                                        │   │   │
│  │  └──────────────────────────────────────────────────────────────────┘   │   │
│  │           │                                                              │   │
│  │           ▼                                                              │   │
│  │  ┌──────────────────┐         ┌──────────────────┐                       │   │
│  │  │ 通过:            │         │ 拒绝:            │                       │   │
│  │  │ · Decision       │         │ · Decision       │                       │   │
│  │  │   (approved)     │         │   (rejected)     │                       │   │
│  │  │ · SignalApproved │───┐     │ · SignalRejected │                       │   │
│  │  │   事件           │   │     │   事件           │                       │   │
│  │  └──────────────────┘   │     │ · 记录原因       │                       │   │
│  │                         │     │ · 流程结束       │                       │   │
│  │                         │     └──────────────────┘                       │   │
│  └─────────────────────────┼────────────────────────────────────────────────┘   │
│                            │                                                    │
│                            │ 事件驱动                                           │
│                            ▼                                                    │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │                      STEP 4: 执行阶段                                    │   │
│  │                      ExecutionService                                    │   │
│  │                                                                          │   │
│  │  ┌──────────────────┐                                                    │   │
│  │  │ 输入:            │                                                    │   │
│  │  │ · Decision       │                                                    │   │
│  │  │   (approved)     │                                                    │   │
│  │  └────────┬─────────┘                                                    │   │
│  │           │                                                              │   │
│  │           ▼                                                              │   │
│  │  ┌──────────────────────────────────────────────────────────────────┐   │   │
│  │  │ 处理步骤:                                                        │   │   │
│  │  │                                                                  │   │   │
│  │  │ 1. 创建订单对象 (Order)                                          │   │   │
│  │  │    · 确定方向 (BUY/SELL)                                         │   │   │
│  │  │    · 确定类型 (MARKET/LIMIT)                                      │   │   │
│  │  │    · 设置数量和价格                                               │   │   │
│  │  │                                                                  │   │   │
│  │  │ 2. 创建 InFlightOrder                                            │   │   │
│  │  │    · 关联订单信息                                                 │   │   │
│  │  │    · 设置超时时间                                                 │   │   │
│  │  │                                                                  │   │   │
│  │  │ 3. 持久化 InFlightOrder (先持久化再提交!)                         │   │   │
│  │  │    · 确保崩溃恢复时能找到                                         │   │   │
│  │  │                                                                  │   │   │
│  │  │ 4. 发布 OrderCreated 事件                                        │   │   │
│  │  │                                                                  │   │   │
│  │  │ 5. 提交订单到交易所                                               │   │   │
│  │  │    · broker.submit_order(order)                                  │   │   │
│  │  │    · 等待响应                                                     │   │   │
│  │  │                                                                  │   │   │
│  │  │ 6. 处理结果                                                       │   │   │
│  │  │    · 成功: 更新订单状态，发布 OrderSubmitted                      │   │   │
│  │  │    · 失败: 发布 OrderFailed，清理 InFlightOrder                   │   │   │
│  │  └──────────────────────────────────────────────────────────────────┘   │   │
│  │           │                                                              │   │
│  │           │                                                              │   │
│  └───────────┼──────────────────────────────────────────────────────────────┘   │
│              │                                                                  │
│  ═══════════════════════════════════════════════════════════════════════════   │
│              │                                                                  │
│              ▼                                                                  │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │                      交易所回报处理                                       │   │
│  │                                                                          │   │
│  │  ┌───────────────────────────────────────────────────────────────────┐  │   │
│  │  │ 订单成交 (OrderFilled):                                           │  │   │
│  │  │                                                                   │  │   │
│  │  │ 1. 更新订单状态                                                   │  │   │
│  │  │ 2. 创建/更新持仓                                                  │  │   │
│  │  │    · 新持仓: 创建 Position，发布 PositionOpened                   │  │   │
│  │  │    · 加仓: 更新数量和均价，发布 PositionIncreased                 │  │   │
│  │  │    · 平仓: 计算盈亏，发布 PositionClosed                          │  │   │
│  │  │ 3. 开仓时: 创建止损单                                             │  │   │
│  │  │ 4. 清理 InFlightOrder                                             │  │   │
│  │  │ 5. 持久化                                                         │  │   │
│  │  └───────────────────────────────────────────────────────────────────┘  │   │
│  │                                                                          │   │
│  └──────────────────────────────────────────────────────────────────────────┘   │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

## 9.3 订单生命周期

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                              订单生命周期                                         │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│                              ┌──────────────┐                                   │
│                              │  PENDING_NEW │                                   │
│                              │   (本地创建)  │                                   │
│                              └───────┬──────┘                                   │
│                                      │                                          │
│                                      │ submit_order()                           │
│                                      ▼                                          │
│                              ┌──────────────┐                                   │
│                              │  SUBMITTED   │                                   │
│                              │  (已提交)     │                                   │
│                              └───────┬──────┘                                   │
│                                      │                                          │
│            ┌─────────────────────────┼─────────────────────────┐                │
│            │                         │                         │                │
│            ▼                         ▼                         ▼                │
│    ┌──────────────┐          ┌──────────────┐          ┌──────────────┐        │
│    │   REJECTED   │          │   ACCEPTED   │          │    FAILED    │        │
│    │   (被拒绝)    │          │   (已接受)    │          │    (失败)    │        │
│    └──────────────┘          └───────┬──────┘          └──────────────┘        │
│          终态                         │                        终态             │
│                                      │                                          │
│                    ┌─────────────────┼─────────────────┐                        │
│                    │                 │                 │                        │
│                    ▼                 ▼                 ▼                        │
│            ┌──────────────┐  ┌──────────────┐  ┌──────────────┐                │
│            │PARTIALLY_FILL│  │    FILLED    │  │PENDING_CANCEL│                │
│            │  (部分成交)   │  │   (完全成交)  │  │   (取消中)   │                │
│            └───────┬──────┘  └──────────────┘  └───────┬──────┘                │
│                    │               终态                 │                        │
│                    │                                    │                        │
│                    └─────────────────┬─────────────────┘                        │
│                                      │                                          │
│                                      ▼                                          │
│                              ┌──────────────┐                                   │
│                              │  CANCELLED   │                                   │
│                              │   (已取消)    │                                   │
│                              └──────────────┘                                   │
│                                    终态                                          │
│                                                                                  │
│  状态说明:                                                                       │
│  ─────────────────────────────────────────────────────────────────────────────  │
│  · PENDING_NEW: 订单已创建，等待提交                                             │
│  · SUBMITTED: 订单已提交，等待交易所确认                                          │
│  · ACCEPTED: 交易所已接受，等待成交                                               │
│  · PARTIALLY_FILLED: 部分成交，还有剩余                                          │
│  · FILLED: 完全成交 (终态)                                                       │
│  · PENDING_CANCEL: 已发送取消请求，等待确认                                       │
│  · CANCELLED: 已取消 (终态)                                                      │
│  · REJECTED: 交易所拒绝 (终态)                                                   │
│  · FAILED: 提交失败 (终态)                                                       │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

## 9.4 持仓生命周期

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                              持仓生命周期                                         │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│  ┌──────────────────────────────────────────────────────────────────────────┐  │
│  │                          开仓阶段                                         │  │
│  │                                                                          │  │
│  │  Signal (做多)                                                           │  │
│  │      │                                                                   │  │
│  │      ▼                                                                   │  │
│  │  Decision (批准)                                                         │  │
│  │      │                                                                   │  │
│  │      ▼                                                                   │  │
│  │  Order (买入)                                                            │  │
│  │      │                                                                   │  │
│  │      ▼                                                                   │  │
│  │  ┌────────────────┐                                                      │  │
│  │  │ PENDING_OPEN   │  订单已提交，等待成交                                 │  │
│  │  └───────┬────────┘                                                      │  │
│  │          │ 成交回报                                                       │  │
│  │          ▼                                                               │  │
│  │  ┌────────────────┐                                                      │  │
│  │  │     OPEN       │  持仓已建立                                          │  │
│  │  └───────┬────────┘                                                      │  │
│  │          │                                                               │  │
│  │          │ 同时创建止损单                                                 │  │
│  │          │                                                               │  │
│  └──────────┼───────────────────────────────────────────────────────────────┘  │
│             │                                                                   │
│             ▼                                                                   │
│  ┌──────────────────────────────────────────────────────────────────────────┐  │
│  │                          持有阶段                                         │  │
│  │                                                                          │  │
│  │  ┌────────────────┐                                                      │  │
│  │  │     OPEN       │                                                      │  │
│  │  │  · 监控盈亏    │                                                      │  │
│  │  │  · 更新价格    │                                                      │  │
│  │  │  · 监控止损单  │                                                      │  │
│  │  └───────┬────────┘                                                      │  │
│  │          │                                                               │  │
│  │          │ 可能触发:                                                      │  │
│  │          │ · 止损触发                                                    │  │
│  │          │ · 止盈触发                                                    │  │
│  │          │ · 策略出场信号                                                 │  │
│  │          │ · 手动平仓                                                    │  │
│  │          │ · 风控强平                                                    │  │
│  │          │                                                               │  │
│  └──────────┼───────────────────────────────────────────────────────────────┘  │
│             │                                                                   │
│             ▼                                                                   │
│  ┌──────────────────────────────────────────────────────────────────────────┐  │
│  │                          平仓阶段                                         │  │
│  │                                                                          │  │
│  │  ┌────────────────┐                                                      │  │
│  │  │ PENDING_CLOSE  │  平仓订单已提交                                      │  │
│  │  └───────┬────────┘                                                      │  │
│  │          │ 成交回报                                                       │  │
│  │          ▼                                                               │  │
│  │  ┌────────────────┐                                                      │  │
│  │  │    CLOSED      │  持仓已平                                            │  │
│  │  │  · 计算盈亏    │                                                      │  │
│  │  │  · 记录交易    │                                                      │  │
│  │  │  · 取消关联订单│                                                      │  │
│  │  └────────────────┘                                                      │  │
│  │                                                                          │  │
│  └──────────────────────────────────────────────────────────────────────────┘  │
│                                                                                  │
│  平仓原因:                                                                       │
│  ─────────────────────────────────────────────────────────────────────────────  │
│  · STOP_LOSS: 止损触发                                                          │
│  · TAKE_PROFIT: 止盈触发                                                        │
│  · SIGNAL: 策略出场信号                                                         │
│  · MANUAL: 手动平仓                                                             │
│  · RISK_CONTROL: 风控强平                                                       │
│  · TIMEOUT: 持仓超时                                                            │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

## 9.5 对账流程

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                              对账流程                                             │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│  触发时机:                                                                       │
│  · 系统启动时                                                                    │
│  · 定时对账 (每小时)                                                             │
│  · 连接恢复时                                                                    │
│                                                                                  │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │ Step 1: 获取交易所持仓                                                    │   │
│  │                                                                          │   │
│  │  exchange_positions = await broker.get_positions()                       │   │
│  │                                                                          │   │
│  └────────────────────────────────────┬────────────────────────────────────┘   │
│                                       │                                         │
│                                       ▼                                         │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │ Step 2: 获取本地持仓                                                      │   │
│  │                                                                          │   │
│  │  local_positions = execution_service.get_positions()                     │   │
│  │                                                                          │   │
│  └────────────────────────────────────┬────────────────────────────────────┘   │
│                                       │                                         │
│                                       ▼                                         │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │ Step 3: 比对                                                             │   │
│  │                                                                          │   │
│  │  for each instrument:                                                    │   │
│  │      exchange = exchange_positions.get(instrument)                       │   │
│  │      local = local_positions.get(instrument)                             │   │
│  │                                                                          │   │
│  │      if exchange != local:                                               │   │
│  │          discrepancies.append({                                          │   │
│  │              instrument, exchange, local, diff                           │   │
│  │          })                                                              │   │
│  │                                                                          │   │
│  └────────────────────────────────────┬────────────────────────────────────┘   │
│                                       │                                         │
│                        ┌──────────────┴──────────────┐                          │
│                        │                             │                          │
│                        ▼                             ▼                          │
│               ┌─────────────────┐           ┌─────────────────┐                │
│               │    无差异       │           │    有差异       │                │
│               │                 │           │                 │                │
│               │ 发布成功事件     │           │ 处理差异        │                │
│               │ ReconciliationCompleted     │                 │                │
│               │ (MATCH)         │           │                 │                │
│               └─────────────────┘           └───────┬─────────┘                │
│                                                     │                          │
│                                                     ▼                          │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │ Step 4: 差异处理                                                         │   │
│  │                                                                          │   │
│  │  策略: 以交易所数据为准                                                   │   │
│  │                                                                          │   │
│  │  1. 记录差异日志 (用于事后分析)                                           │   │
│  │  2. 发布告警通知                                                          │   │
│  │  3. 更新本地状态                                                          │   │
│  │     execution_service.sync_position(instrument, exchange_position)       │   │
│  │  4. 检查止损单是否存在，不存在则补单                                       │   │
│  │  5. 发布对账完成事件 ReconciliationCompleted(MISMATCH)                    │   │
│  │                                                                          │   │
│  └─────────────────────────────────────────────────────────────────────────┘   │
│                                                                                  │
│  差异类型:                                                                       │
│  ─────────────────────────────────────────────────────────────────────────────  │
│  · 数量不一致: 本地记录的持仓数量与交易所不符                                     │
│  · 方向不一致: 本地以为是多，交易所是空 (或反之)                                  │
│  · 缺失持仓: 交易所有持仓，本地没有记录                                          │
│  · 多余记录: 本地有记录，交易所没有持仓                                          │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

## 9.6 异常处理流程

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                              异常处理流程                                         │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │                       1. 连接断开处理                                    │   │
│  │                                                                          │   │
│  │  触发: WebSocket 断开 / API 超时                                         │   │
│  │                                                                          │   │
│  │  ┌──────────────────────────────────────────────────────────────────┐   │   │
│  │  │ 1. 发布 ConnectionLost 事件                                       │   │   │
│  │  │ 2. 暂停新订单提交                                                 │   │   │
│  │  │ 3. 启动重连                                                       │   │   │
│  │  │    · 指数退避重试 (1s, 2s, 4s, 8s...)                             │   │   │
│  │  │    · 最大重试次数限制                                              │   │   │
│  │  │ 4. 重连成功:                                                      │   │   │
│  │  │    · 发布 ConnectionRestored 事件                                 │   │   │
│  │  │    · 执行对账                                                     │   │   │
│  │  │    · 恢复数据订阅                                                 │   │   │
│  │  │    · 恢复正常交易                                                 │   │   │
│  │  │ 5. 重连失败:                                                      │   │   │
│  │  │    · 发送告警                                                     │   │   │
│  │  │    · 持续重试 / 停止系统                                          │   │   │
│  │  └──────────────────────────────────────────────────────────────────┘   │   │
│  └─────────────────────────────────────────────────────────────────────────┘   │
│                                                                                  │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │                       2. 订单失败处理                                    │   │
│  │                                                                          │   │
│  │  情况 A: 网络超时 (不确定是否成功)                                        │   │
│  │  ┌──────────────────────────────────────────────────────────────────┐   │   │
│  │  │ 1. 保持 InFlightOrder 状态为 TIMEOUT                              │   │   │
│  │  │ 2. 查询订单状态: broker.get_order(client_order_id)                │   │   │
│  │  │ 3. 若存在: 更新本地状态                                            │   │   │
│  │  │ 4. 若不存在: 标记失败，清理 InFlightOrder                          │   │   │
│  │  └──────────────────────────────────────────────────────────────────┘   │   │
│  │                                                                          │   │
│  │  情况 B: 明确被拒绝                                                      │   │
│  │  ┌──────────────────────────────────────────────────────────────────┐   │   │
│  │  │ 1. 记录拒绝原因                                                    │   │   │
│  │  │ 2. 发布 OrderRejected 事件                                        │   │   │
│  │  │ 3. 清理 InFlightOrder                                             │   │   │
│  │  │ 4. 根据原因决定是否重试:                                           │   │   │
│  │  │    · 余额不足: 不重试                                              │   │   │
│  │  │    · 价格无效: 不重试                                              │   │   │
│  │  │    · 系统繁忙: 可重试                                              │   │   │
│  │  └──────────────────────────────────────────────────────────────────┘   │   │
│  └─────────────────────────────────────────────────────────────────────────┘   │
│                                                                                  │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │                       3. 止损单缺失处理                                  │   │
│  │                                                                          │   │
│  │  触发: 定时检查 / 对账发现                                               │   │
│  │                                                                          │   │
│  │  ┌──────────────────────────────────────────────────────────────────┐   │   │
│  │  │ 1. 发布 StopLossMissing 事件                                      │   │   │
│  │  │ 2. 发送告警                                                       │   │   │
│  │  │ 3. 补建止损单                                                     │   │   │
│  │  │    · 使用原始信号的止损价                                          │   │   │
│  │  │    · 若无法获取，使用保守止损 (ATR * N)                            │   │   │
│  │  │ 4. 若补单失败:                                                    │   │   │
│  │  │    · 再次告警                                                     │   │   │
│  │  │    · 考虑市价平仓                                                 │   │   │
│  │  └──────────────────────────────────────────────────────────────────┘   │   │
│  └─────────────────────────────────────────────────────────────────────────┘   │
│                                                                                  │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │                       4. 熔断机制                                        │   │
│  │                                                                          │   │
│  │  触发条件:                                                               │   │
│  │  · 日亏损达到限制                                                        │   │
│  │  · 回撤达到限制                                                          │   │
│  │  · 连续亏损达到限制                                                      │   │
│  │  · 异常订单频率 (如短时间大量失败)                                        │   │
│  │                                                                          │   │
│  │  ┌──────────────────────────────────────────────────────────────────┐   │   │
│  │  │ 1. 发布 CircuitBreakerTriggered 事件                              │   │   │
│  │  │ 2. 设置风控状态为 CIRCUIT_BREAKER                                  │   │   │
│  │  │ 3. 停止接受新信号                                                  │   │   │
│  │  │ 4. 现有持仓处理:                                                   │   │   │
│  │  │    · 保留止损单                                                    │   │   │
│  │  │    · 不做其他操作 (除非手动干预)                                    │   │   │
│  │  │ 5. 发送紧急告警                                                    │   │   │
│  │  │ 6. 等待手动恢复 / 定时恢复                                         │   │   │
│  │  └──────────────────────────────────────────────────────────────────┘   │   │
│  └─────────────────────────────────────────────────────────────────────────┘   │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

## 9.7 回测流程

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                              回测流程                                             │
├─────────────────────────────────────────────────────────────────────────────────┤
│                                                                                  │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │ 1. 初始化                                                                 │   │
│  │                                                                          │   │
│  │  ┌──────────────────────────────────────────────────────────────────┐   │   │
│  │  │ · 创建 SimulatedBroker (模拟交易所)                               │   │   │
│  │  │ · 创建 HistoricalDataSource (历史数据源)                          │   │   │
│  │  │ · 复用领域服务 (AnalysisService, StrategyService, RiskService)    │   │   │
│  │  │ · 初始化模拟账户 (设置初始资金、杠杆)                               │   │   │
│  │  │ · 加载历史数据 (K线)                                               │   │   │
│  │  │ · 预热指标 (使用前 N 根K线计算初始指标值)                           │   │   │
│  │  └──────────────────────────────────────────────────────────────────┘   │   │
│  └────────────────────────────────────┬────────────────────────────────────┘   │
│                                       │                                         │
│                                       ▼                                         │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │ 2. 主循环                                                                 │   │
│  │                                                                          │   │
│  │  for each bar in historical_data:                                        │   │
│  │                                                                          │   │
│  │  ┌──────────────────────────────────────────────────────────────────┐   │   │
│  │  │ a. 更新模拟交易所时间                                             │   │   │
│  │  │    simulated_broker.set_time(bar.timestamp)                      │   │   │
│  │  │                                                                  │   │   │
│  │  │ b. 更新价格 (用于盈亏计算和止损检查)                               │   │   │
│  │  │    simulated_broker.update_price(bar.instrument, bar.candle)     │   │   │
│  │  │                                                                  │   │   │
│  │  │ c. 检查止损/止盈触发                                              │   │   │
│  │  │    simulated_broker.check_stop_orders(bar.candle)                │   │   │
│  │  │    (使用 bar 的 high/low 判断是否触发)                            │   │   │
│  │  │                                                                  │   │   │
│  │  │ d. 处理K线 (与实盘完全相同的流程)                                  │   │   │
│  │  │    analysis_service.analyze(bar.instrument, bar.candle)          │   │   │
│  │  │    → 触发分析 → 触发策略 → 触发风控 → 触发执行                    │   │   │
│  │  │                                                                  │   │   │
│  │  │ e. 处理待成交订单                                                 │   │   │
│  │  │    simulated_broker.process_pending_orders(bar.candle)           │   │   │
│  │  │    (检查限价单是否成交)                                           │   │   │
│  │  │                                                                  │   │   │
│  │  │ f. 记录权益                                                       │   │   │
│  │  │    equity_curve.append(simulated_broker.get_equity())            │   │   │
│  │  └──────────────────────────────────────────────────────────────────┘   │   │
│  │                                                                          │   │
│  └────────────────────────────────────┬────────────────────────────────────┘   │
│                                       │                                         │
│                                       ▼                                         │
│  ┌─────────────────────────────────────────────────────────────────────────┐   │
│  │ 3. 生成报告                                                               │   │
│  │                                                                          │   │
│  │  ┌──────────────────────────────────────────────────────────────────┐   │   │
│  │  │ · 计算收益指标 (总收益、年化收益、夏普比率...)                     │   │   │
│  │  │ · 计算风险指标 (最大回撤、波动率、VaR...)                          │   │   │
│  │  │ · 计算交易统计 (胜率、盈亏比、平均持仓时间...)                     │   │   │
│  │  │ · 生成权益曲线                                                    │   │   │
│  │  │ · 生成交易列表                                                    │   │   │
│  │  │ · 输出报告                                                        │   │   │
│  │  └──────────────────────────────────────────────────────────────────┘   │   │
│  └─────────────────────────────────────────────────────────────────────────┘   │
│                                                                                  │
│  回测与实盘的区别:                                                               │
│  ─────────────────────────────────────────────────────────────────────────────  │
│  1. 时间由引擎控制，非实时                                                       │
│  2. 使用 SimulatedBroker 而非真实交易所                                          │
│  3. 订单立即处理，无网络延迟                                                      │
│  4. 模拟滑点和手续费                                                             │
│  5. 无通知告警                                                                   │
│                                                                                  │
│  共同点:                                                                         │
│  ─────────────────────────────────────────────────────────────────────────────  │
│  1. 使用完全相同的领域服务                                                       │
│  2. 使用完全相同的策略逻辑                                                       │
│  3. 使用完全相同的风控规则                                                       │
│  4. 使用完全相同的事件流                                                         │
│                                                                                  │
└─────────────────────────────────────────────────────────────────────────────────┘
```

---

# 结语

本文档定义了 z-trade 系统的 v4.0 架构，采用六边形架构 + 领域驱动设计 + 事件驱动的方式，实现了：

1. **清晰的职责边界**: 每个服务有明确的 DO 和 DON'T
2. **可插拔的组件**: 分类器、分析器、策略、风控门都可替换
3. **统一的模式**: 实盘/模拟/回测使用同一套核心逻辑
4. **完整的事件流**: 组件间通过事件解耦
5. **可靠的执行**: InFlightOrder 机制确保订单不丢失

**下一步**:
- 根据此架构进行代码实现
- 先实现核心领域模型和服务
- 再实现适配器
- 最后实现引擎和组装

---

*文档版本: v4.0*
*最后更新: 2025-11-30*
