# Z-Trade 回测框架与实盘交易模块实现方案

> **作者**：策略开发工程师
> **日期**：2026-02-21
> **依据**：ADR-007/008/009/018/018-supplement-01、SYSTEM_ARCHITECTURE_v7、Thread B 裁决
> **状态**：设计方案

---

## 一、回测框架设计

### 1.1 数据加载器

#### 1.1.1 统一数据模型

所有数据源最终输出统一的 Candle 数据模型，DataEngine 只消费事件流，不关心来源：

```python
from dataclasses import dataclass
from decimal import Decimal

@dataclass(frozen=True)
class Candle:
    """统一K线数据模型"""
    symbol: str
    interval: str           # "1m", "5m", "1h", "1d"
    timestamp: int          # 开盘时间 (ms)
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    is_closed: bool         # K线是否已收盘（实盘中最后一根未收盘）
```

#### 1.1.2 IDataSource 接口

```python
from abc import ABC, abstractmethod
from typing import Callable

class IDataSource(ABC):
    """数据源统一接口"""

    @abstractmethod
    def subscribe(
        self,
        symbol: str,
        interval: str,
        callback: Callable[[Candle], None]
    ) -> None:
        """订阅K线数据，新K线到达时调用 callback"""
        pass

    @abstractmethod
    def get_history(
        self,
        symbol: str,
        interval: str,
        start: int,     # 开始时间 (ms)
        end: int        # 结束时间 (ms)
    ) -> list[Candle]:
        """获取历史K线（用于策略预热）"""
        pass

    @abstractmethod
    def close(self) -> None:
        """关闭数据源，释放资源"""
        pass
```

#### 1.1.3 数据源适配器实现

```
IDataSource
├── HistoricalDataSource     # 回测：从 Parquet 读取，按 SimulatedClock 逐条推送
├── MarketDataAdapter        # 实盘/Paper：从交易所 WebSocket 接收实时数据
├── CSVDataSource            # 回测（简易）：从 CSV 读取
└── DatabaseDataSource       # 回测（可选）：从 TimescaleDB/ClickHouse 读取
```

**HistoricalDataSource 核心设计**：模拟流式行为，使 DataEngine 处理逻辑在回测和实盘之间完全一致。

```python
class HistoricalDataSource(IDataSource):
    """回测数据源：从 Parquet 文件按时间顺序逐条推送"""

    def __init__(self, data_dir: str, clock: SimulatedClock):
        self._data_dir = data_dir       # data/candles/{exchange}/{symbol}/{interval}/
        self._clock = clock
        self._subscriptions: dict[tuple[str, str], Callable] = {}
        self._candle_buffer: list[Candle] = []  # 按时间排序的全部K线

    def subscribe(self, symbol: str, interval: str, callback: Callable) -> None:
        self._subscriptions[(symbol, interval)] = callback

    def get_history(self, symbol, interval, start, end) -> list[Candle]:
        """预热期数据直接从 Parquet 批量读取"""
        return self._load_parquet_range(symbol, interval, start, end)

    def load_and_prepare(self, start: int, end: int) -> None:
        """预加载数据到内存，按时间排序（回测启动时调用）"""
        for (symbol, interval) in self._subscriptions:
            candles = self._load_parquet_range(symbol, interval, start, end)
            self._candle_buffer.extend(candles)
        self._candle_buffer.sort(key=lambda c: c.timestamp)

    def next(self) -> Candle | None:
        """返回下一根K线（BacktestEngine 主循环调用）"""
        if not self._candle_buffer:
            return None
        candle = self._candle_buffer.pop(0)
        # 推进模拟时钟到这根K线的时间
        self._clock.advance_to(candle.timestamp)
        # 调用订阅回调
        key = (candle.symbol, candle.interval)
        if key in self._subscriptions:
            self._subscriptions[key](candle)
        return candle

    def _load_parquet_range(self, symbol, interval, start, end) -> list[Candle]:
        """从 Parquet 文件加载指定范围的K线"""
        # 按月分片读取：data/candles/{exchange}/{symbol}/{interval}/2024-01.parquet
        # 使用 pyarrow 读取，过滤时间范围
        pass
```

**数据存储规范**（ADR-010）：

```
data/candles/{exchange}/{symbol}/{interval}/
├── 2024-01.parquet     # 按月分片
├── 2024-02.parquet
└── ...

# Parquet schema:
# timestamp: int64 (ms)
# open: string (Decimal 精度)
# high: string
# low: string
# close: string
# volume: string
```

### 1.2 时钟驱动机制

**决策：事件驱动（而非时间驱动）**

| 方式 | 描述 | 优缺点 |
|------|------|--------|
| 时间驱动 | 每隔固定间隔推进时钟 | 简单，但无数据的时间段浪费计算 |
| **事件驱动** | 每有新K线数据才推进时钟 | 高效，跳过无数据区间 |

```python
class SimulatedClock(IClock):
    """模拟时钟：由外部事件驱动推进"""

    def __init__(self, start_time: int):
        self._current_time: int = start_time    # 当前模拟时间 (ms)

    def now(self) -> datetime:
        return datetime.fromtimestamp(self._current_time / 1000, tz=timezone.utc)

    def timestamp_ms(self) -> int:
        return self._current_time

    def advance_to(self, timestamp_ms: int) -> None:
        """推进时钟到指定时间（只能前进，不能后退）"""
        if timestamp_ms < self._current_time:
            raise ValueError("Clock cannot go backwards")
        self._current_time = timestamp_ms


class SystemClock(IClock):
    """系统时钟：实盘和 Paper 模式使用"""

    def now(self) -> datetime:
        return datetime.now(tz=timezone.utc)

    def timestamp_ms(self) -> int:
        return int(datetime.now(tz=timezone.utc).timestamp() * 1000)
```

### 1.3 回测执行流程

```
┌─────────────────────────────────────────────────────────────────┐
│                     回测执行流程                                  │
├─────────────────────────────────────────────────────────────────┤
│                                                                  │
│  Phase 1: 初始化                                                 │
│  ─────────────────                                               │
│  1. 加载配置 (策略参数 + 风控规则 + FillModel + FeeModel)         │
│  2. 创建组件：                                                   │
│     SimulatedClock → MessageBus → DataEngine → SignalEngine      │
│     → RiskEngine → BacktestExecutor → OrderProcessor             │
│     → Portfolio → NullStateManager → ProtectionEngine            │
│  3. 注册 MessageBus 订阅关系                                     │
│  4. 加载策略实例                                                 │
│  5. HistoricalDataSource.load_and_prepare(start, end)            │
│  6. 保存配置快照 (含 git commit hash)                            │
│                                                                  │
│  Phase 2: 预热期 (Warmup)                                       │
│  ─────────────────                                               │
│  1. 从 HistoricalDataSource.get_history() 获取预热数据           │
│  2. 逐条喂给 DataEngine → SignalEngine (只计算指标，不产生信号)   │
│  3. 预热完成后启用信号生成                                       │
│                                                                  │
│  Phase 3: 主循环                                                 │
│  ─────────────────                                               │
│  while candle = data_source.next():                              │
│      1. SimulatedClock 推进到 candle.timestamp                   │
│      2. DataEngine.on_candle(candle) → K线聚合                   │
│      3. SignalEngine.on_bar(candle) → 策略计算 → 信号生成        │
│      4. RiskEngine.check_signal(signal) → 风控检查               │
│         ├─ 通过 → OrderInitialized → BacktestExecutor            │
│         └─ 拒绝 → SignalRejectedEvent → 统计记录                 │
│      5. BacktestExecutor.on_price_update() → 检查挂单触发        │
│      6. OrderProcessor.process(event) → 状态更新                 │
│      7. Portfolio.on_position_event() → 持仓/PnL 更新            │
│                                                                  │
│  Phase 4: 结束清算                                               │
│  ─────────────────                                               │
│  1. 强制平仓所有活跃持仓 (最后收盘价)                            │
│  2. 计算最终绩效指标                                             │
│  3. 生成回测报告 (result.json + report.html)                     │
│  4. 持久化事件日志 (events/*.jsonl)                              │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

**BacktestEngine 核心类**：

```python
class BacktestEngine:
    """回测引擎：编排整个回测流程"""

    def __init__(self, config: BacktestConfig):
        self._config = config

        # Phase 1: 创建组件
        self._clock = SimulatedClock(config.start_time)
        self._message_bus = MessageBus()
        self._cache = Cache()
        self._null_state_manager = NullStateManager()

        # 核心引擎（与实盘完全相同的类）
        self._data_engine = DataEngine(self._message_bus, self._clock)
        self._signal_engine = SignalEngine(self._message_bus, self._clock)
        self._risk_engine = RiskEngine(self._message_bus, self._clock, config.risk_config)
        self._portfolio = Portfolio(self._message_bus, self._clock)
        self._protection_engine = ProtectionEngine(self._message_bus, self._clock)

        # 回测专用组件
        self._fill_model = self._create_fill_model(config.fill_model_config)
        self._fee_model = FeeModel(config.fee_config)
        self._executor = BacktestExecutor(
            clock=self._clock,
            message_bus=self._message_bus,
            fill_model=self._fill_model,
            fee_model=self._fee_model,
        )
        self._order_processor = OrderProcessor(
            self._message_bus, self._null_state_manager, self._cache
        )
        self._data_source = HistoricalDataSource(config.data_dir, self._clock)

        # 指标收集器
        self._metrics_collector = MetricsCollector(self._message_bus)

        # 注册 MessageBus 订阅
        self._register_subscriptions()

    def run(self) -> BacktestResult:
        """执行完整回测"""
        # Phase 2: 预热
        self._warmup()

        # Phase 3: 主循环
        while True:
            candle = self._data_source.next()
            if candle is None:
                break
            self._process_candle(candle)

        # Phase 4: 清算
        self._liquidate_all_positions()

        # 生成结果
        return self._generate_result()

    def _warmup(self) -> None:
        """预热期：计算指标但不生成信号"""
        self._signal_engine.set_warmup_mode(True)
        warmup_candles = self._data_source.get_history(
            symbol=self._config.symbol,
            interval=self._config.interval,
            start=self._config.warmup_start,
            end=self._config.start_time,
        )
        for candle in warmup_candles:
            self._clock.advance_to(candle.timestamp)
            self._data_engine.on_candle(candle)
        self._signal_engine.set_warmup_mode(False)

    def _process_candle(self, candle: Candle) -> None:
        """处理单根K线（主循环内）"""
        # 价格更新 → 检查挂单触发
        self._executor.on_price_update(
            candle.close, self._clock.timestamp_ms()
        )
        # DataEngine 处理
        self._data_engine.on_candle(candle)
```

### 1.4 性能指标计算

```python
@dataclass
class BacktestMetrics:
    """回测绩效指标"""

    # 收益类
    total_return: float             # 总收益率
    annualized_return: float        # 年化收益率

    # 风险类
    max_drawdown: float             # 最大回撤
    max_drawdown_duration: int      # 最大回撤持续时间（天）
    volatility: float               # 年化波动率

    # 风险调整收益
    sharpe_ratio: float             # 夏普比率 (无风险利率 = 0)
    calmar_ratio: float             # 卡玛比率 = 年化收益 / 最大回撤
    sortino_ratio: float            # 索提诺比率（只考虑下行波动）

    # 交易统计
    total_trades: int               # 总交易数
    win_rate: float                 # 胜率
    profit_factor: float            # 盈亏比 = 总盈利 / 总亏损
    avg_win: float                  # 平均盈利
    avg_loss: float                 # 平均亏损
    max_consecutive_wins: int       # 最大连胜
    max_consecutive_losses: int     # 最大连亏

    # 信号统计（含 SignalRejectedEvent）
    total_signals: int              # 总信号数
    rejected_signals: int           # 被拒信号数
    signal_rejection_rate: float    # 信号被拒率
    rejection_reasons: dict[str, int]  # 按拒绝原因分类

    # 执行统计
    avg_slippage: float             # 平均滑点
    total_commission: float         # 总手续费

    # 时间范围
    start_time: int
    end_time: int
    duration_days: int


class MetricsCalculator:
    """绩效指标计算器"""

    @staticmethod
    def calculate(
        equity_curve: list[float],
        trades: list[Trade],
        signals: list[Signal],
        rejected_signals: list[SignalRejectedEvent],
        risk_free_rate: float = 0.0,
    ) -> BacktestMetrics:
        pass

    @staticmethod
    def sharpe_ratio(returns: list[float], risk_free_rate: float = 0.0) -> float:
        """Sharpe = (mean(R) - Rf) / std(R) * sqrt(252)"""
        if not returns:
            return 0.0
        excess = [r - risk_free_rate / 252 for r in returns]
        mean_excess = sum(excess) / len(excess)
        std = (sum((r - mean_excess) ** 2 for r in excess) / len(excess)) ** 0.5
        if std == 0:
            return 0.0
        return mean_excess / std * (252 ** 0.5)

    @staticmethod
    def max_drawdown(equity_curve: list[float]) -> tuple[float, int]:
        """返回 (最大回撤比例, 持续天数)"""
        peak = equity_curve[0]
        max_dd = 0.0
        max_dd_duration = 0
        current_dd_start = 0
        for i, equity in enumerate(equity_curve):
            if equity > peak:
                peak = equity
                current_dd_start = i
            dd = (peak - equity) / peak
            if dd > max_dd:
                max_dd = dd
                max_dd_duration = i - current_dd_start
        return max_dd, max_dd_duration

    @staticmethod
    def calmar_ratio(annualized_return: float, max_drawdown: float) -> float:
        """Calmar = 年化收益率 / 最大回撤"""
        if max_drawdown == 0:
            return 0.0
        return annualized_return / max_drawdown
```

### 1.5 多品种/多策略并行回测的资源隔离

```
┌───────────────────────────────────────────────────────────────┐
│                   多策略并行回测架构                            │
├───────────────────────────────────────────────────────────────┤
│                                                                │
│  BacktestRunner (调度器)                                       │
│  ├── BacktestEngine (策略A: BTC趋势)                          │
│  │   ├── 独立 SimulatedClock                                  │
│  │   ├── 独立 MessageBus                                      │
│  │   ├── 独立 Portfolio                                       │
│  │   └── 独立 Cache                                           │
│  │                                                             │
│  ├── BacktestEngine (策略B: ETH网格)                          │
│  │   ├── 独立 SimulatedClock                                  │
│  │   ├── 独立 MessageBus                                      │
│  │   ├── 独立 Portfolio                                       │
│  │   └── 独立 Cache                                           │
│  │                                                             │
│  └── 共享资源                                                  │
│      └── HistoricalDataSource (只读，可共享)                   │
│                                                                │
│  隔离策略：                                                    │
│  · 每个 BacktestEngine 是完全独立的实例                        │
│  · 共享数据源（只读，线程安全）                                │
│  · 可用 multiprocessing 并行（CPU 密集型）                     │
│  · 结果汇总由 BacktestRunner 负责                             │
│                                                                │
└───────────────────────────────────────────────────────────────┘
```

```python
class BacktestRunner:
    """多策略回测调度器"""

    def run_parallel(
        self,
        configs: list[BacktestConfig],
        max_workers: int = 4,
    ) -> list[BacktestResult]:
        """并行运行多个回测"""
        from concurrent.futures import ProcessPoolExecutor

        with ProcessPoolExecutor(max_workers=max_workers) as pool:
            futures = [pool.submit(self._run_single, cfg) for cfg in configs]
            return [f.result() for f in futures]

    @staticmethod
    def _run_single(config: BacktestConfig) -> BacktestResult:
        engine = BacktestEngine(config)
        return engine.run()
```

### 1.6 回测配置与输出

**启动方式**（与 v7 架构一致）：

```bash
python -m ztrade.backtest \
  --strategy btc_trend \
  --start 2024-01-01 \
  --end 2024-12-01 \
  --warmup-days 30 \
  --fill-model slippage \
  --output ./reports/
```

**输出结构**：

```
reports/btc_trend_2024-01-01_2024-12-01/
├── result.json         # 结构化数据（trades, metrics, equity curve）
├── report.html         # 可视化报告（含信号拒绝分析章节）
├── config.yaml         # 配置快照（扩展版，含 git hash）
└── events/
    ├── order_events.jsonl      # 订单事件日志
    ├── position_events.jsonl   # 持仓事件日志
    └── signal_events.jsonl     # 信号事件（含 SignalRejectedEvent）
```

**配置快照（扩展版）**：

```yaml
# config.yaml
strategy:
  name: btc_trend
  version: "abc1234"            # git commit hash
  parameters:
    fast_ma: 10
    slow_ma: 30
    atr_multiplier: 2.0
risk:
  max_position_size: 0.1
  max_daily_loss: 0.02
  order_rate_limit: 10          # 每分钟最多10笔
fill_model:
  type: SlippageFillModel
  params:
    slippage_ticks: 1
    random_seed: 42
fee_model:
  maker: 0.0002
  taker: 0.0005
data:
  source: "data/candles/binance/BTCUSDT/1h/"
  range: "2024-01-01 ~ 2024-12-01"
  warmup_days: 30
  candle_count: 8760
clock:
  type: SimulatedClock
```

---

## 二、实盘交易模块

### 2.1 交易节点启动序列

```
┌─────────────────────────────────────────────────────────────────┐
│                  Trading Node 启动序列 (Live)                    │
├─────────────────────────────────────────────────────────────────┤
│                                                                  │
│  Step 1: 加载配置                                                │
│  ────────────────                                                │
│  · 读取 .env (API Key, Redis URL, MODE=live)                    │
│  · 读取 YAML (交易所配置, 策略定义, 风控结构)                    │
│  · 校验配置完整性 → 失败则 exit(2)                               │
│                                                                  │
│  Step 2: 基础设施连接                                            │
│  ────────────────                                                │
│  · 连接 Redis → 重试3次 → 失败则 exit(1)                        │
│  · 加载运行时配置 (Layer 3: SQLite → Redis 缓存)                │
│                                                                  │
│  Step 3: 交易所连接                                              │
│  ────────────────                                                │
│  · 创建 ConnectionManager                                        │
│  · 连接行情 WebSocket → 重试3次                                  │
│  · 连接私有 WebSocket → 重试3次                                  │
│  · REST API 健康检查 → 失败则 exit(1)                            │
│                                                                  │
│  Step 4: 状态恢复                                                │
│  ────────────────                                                │
│  · 从交易所 REST API 查询当前持仓                                │
│  · 从交易所 REST API 查询活跃订单                                │
│  · 从 EventWriter 加载最近事件日志                               │
│  · 重建 Order/Position 状态 (事件溯源恢复)                       │
│  · 校验持仓保护状态 (每仓必须有止损)                             │
│                                                                  │
│  Step 5: 引擎初始化 (按顺序)                                    │
│  ────────────────                                                │
│  · MessageBus → DataEngine → Portfolio → RiskEngine              │
│  · → SignalEngine → ExecutionEngine → ProtectionEngine           │
│  · → OrderProcessor → StateManager → CommandHandler              │
│                                                                  │
│  Step 6: 策略加载                                                │
│  ────────────────                                                │
│  · 实例化策略类，注入 IClock(SystemClock) + MessageBus           │
│  · 策略预热 (用最近N根历史K线调用 on_bar)                        │
│  · 注册策略事件订阅                                              │
│                                                                  │
│  Step 7: 开始运行                                                │
│  ────────────────                                                │
│  · 状态 → RUNNING                                                │
│  · 开始接收实时行情数据                                          │
│  · 启动 CommandHandler (监听 Redis cmd:{exchange} 队列)          │
│  · 启动 StateManager (定时同步到 Redis)                          │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

### 2.2 实时 K 线聚合

```python
class CandleAggregator:
    """Tick/Trade → K线 OHLCV 聚合器"""

    def __init__(
        self,
        symbol: str,
        interval: str,
        clock: IClock,
        on_candle: Callable[[Candle], None],
    ):
        self._symbol = symbol
        self._interval = interval
        self._clock = clock
        self._on_candle = on_candle

        # 当前正在构建的K线
        self._current_open: Decimal | None = None
        self._current_high: Decimal = Decimal(0)
        self._current_low: Decimal = Decimal("Infinity")
        self._current_close: Decimal = Decimal(0)
        self._current_volume: Decimal = Decimal(0)
        self._current_bar_start: int = 0

    def on_trade(self, price: Decimal, qty: Decimal, ts: int) -> None:
        """处理每笔成交"""
        bar_start = self._align_to_interval(ts)

        # 新K线开始
        if bar_start != self._current_bar_start:
            if self._current_open is not None:
                # 发送已完成的K线
                self._emit_candle(is_closed=True)
            self._reset(bar_start, price)

        # 更新 OHLCV
        if self._current_open is None:
            self._current_open = price
        self._current_high = max(self._current_high, price)
        self._current_low = min(self._current_low, price)
        self._current_close = price
        self._current_volume += qty

    def on_kline_ws(self, kline: dict) -> None:
        """处理交易所 WebSocket 推送的K线更新"""
        candle = Candle(
            symbol=self._symbol,
            interval=self._interval,
            timestamp=kline["t"],       # 开盘时间
            open=Decimal(kline["o"]),
            high=Decimal(kline["h"]),
            low=Decimal(kline["l"]),
            close=Decimal(kline["c"]),
            volume=Decimal(kline["v"]),
            is_closed=kline["x"],       # 交易所标识是否收盘
        )
        self._on_candle(candle)

    def _emit_candle(self, is_closed: bool) -> None:
        candle = Candle(
            symbol=self._symbol,
            interval=self._interval,
            timestamp=self._current_bar_start,
            open=self._current_open,
            high=self._current_high,
            low=self._current_low,
            close=self._current_close,
            volume=self._current_volume,
            is_closed=is_closed,
        )
        self._on_candle(candle)
```

### 2.3 订单执行反馈闭环

```
┌───────────────────────────────────────────────────────────────┐
│                  订单执行反馈闭环 (Live)                        │
├───────────────────────────────────────────────────────────────┤
│                                                                │
│  SignalEngine                                                  │
│      │ Signal                                                  │
│      ▼                                                         │
│  RiskEngine.check_signal()                                     │
│      │                                                         │
│      ├─ 拒绝 → SignalRejectedEvent → MessageBus               │
│      │                                                         │
│      └─ 通过 → OrderInitialized                                │
│           │                                                    │
│           ▼                                                    │
│  LiveExecutor.submit_order()                                   │
│      │                                                         │
│      ├─ REST API POST /order ─────────────────────────────┐   │
│      │                                                     │   │
│      │  ┌──────────────────────────────────────────────┐  │   │
│      │  │           交易所 (Exchange)                    │  │   │
│      │  │                                               │  │   │
│      │  │  REST 响应: OrderAccepted / OrderRejected     │  │   │
│      │  │  WS 推送:   OrderFilled / OrderCanceled /...  │  │   │
│      │  └───────────────────────┬───────────────────────┘  │   │
│      │                          │                          │   │
│      │    ┌─────────────────────┘                          │   │
│      │    │ WebSocket 回调                                 │   │
│      │    ▼                                                │   │
│      │  LiveExecutor._convert_to_order_event()             │   │
│      │    │ 转换为标准 OrderEvent                          │   │
│      │    ▼                                                │   │
│      │  asyncio.Queue (线程安全入队)                       │   │
│      │    │                                                │   │
│      │    ▼ 单线程消费                                     │   │
│      │  OrderProcessor.process(event)                      │   │
│      │    │                                                │   │
│      │    ├─ Order.apply(event) → 状态更新                 │   │
│      │    ├─ Cache.update_order()                          │   │
│      │    ├─ Position.apply(fill) → 持仓更新 (if filled)  │   │
│      │    ├─ MessageBus.publish() → 通知各引擎             │   │
│      │    └─ StateManager.sync() → Redis 状态同步          │   │
│      │                                                     │   │
│      │  Portfolio.on_position_event()                      │   │
│      │    └─ 更新盈亏、权益曲线                            │   │
│      │                                                     │   │
│      │  ProtectionEngine.on_position_event()               │   │
│      │    └─ 确保持仓有止损保护                            │   │
│      │                                                     │   │
│      │  Strategy.on_order_event() / on_position_event()    │   │
│      │    └─ 策略回调（可选逻辑）                          │   │
│                                                                │
└───────────────────────────────────────────────────────────────┘
```

### 2.4 异常处理分级

```python
class ExceptionHandler:
    """交易节点异常处理分级"""

    # 分级策略基于 ADR-013
    EXCEPTION_LEVELS = {
        # Level 1: 网络中断 (RETRYABLE)
        "network": {
            "ws_disconnect": "指数退避重连, max=60s",
            "rest_timeout": "重试3次, base=1s",
            "rest_429": "等待 Retry-After 后重试",
            "redis_disconnect": "指数退避重连, max=30s",
        },
        # Level 2: 交易所错误 (NON_RETRYABLE / RETRYABLE)
        "exchange": {
            "insufficient_balance": "NON_RETRYABLE: 记录日志, 发布事件, 通知策略",
            "invalid_quantity": "NON_RETRYABLE: 记录日志, 策略需修正参数",
            "order_rejected": "NON_RETRYABLE: 记录日志, 生成 OrderRejected 事件",
            "server_error_5xx": "RETRYABLE: 重试3次",
            "api_key_invalid": "FATAL: 立即停止进程, CRITICAL 告警",
        },
        # Level 3: 策略异常 (隔离处理)
        "strategy": {
            "strategy_exception": "捕获异常, 记录ERROR日志, 停止该策略, 不影响其他策略",
            "signal_timeout": "跳过本周期信号, WARNING日志",
            "invalid_signal": "忽略信号, WARNING日志",
        },
    }
```

**实盘异常与回测的关系**：回测中不存在 Level 1（网络中断）和大部分 Level 2（交易所错误）。Level 3（策略异常）在回测中同样需要处理——策略代码的异常不应中断回测进程。

---

## 三、Paper Trading 模块

### 3.1 与实盘的区别

```
┌───────────────────────────────────────────────────────────┐
│              Paper vs Live 组件对比                         │
├───────────────────────────────────────────────────────────┤
│                                                            │
│  组件              Live                Paper               │
│  ─────────────────────────────────────────────────────    │
│  IDataSource       MarketDataAdapter   MarketDataAdapter   │
│                    (相同：真实行情)    (相同：真实行情)    │
│                                                            │
│  IClock            SystemClock         SystemClock          │
│                    (相同)              (相同)               │
│                                                            │
│  IExecutor         LiveExecutor        PaperExecutor        │
│                    (交易所API)         (本地仿真撮合)      │
│                                                            │
│  IStateManager     RedisStateManager   RedisStateManager    │
│                    (相同)              (相同：Paper也写     │
│                                        Redis供监控)        │
│                                                            │
│  所有核心引擎      完全相同             完全相同             │
│  (DataEngine,                                              │
│   SignalEngine,                                            │
│   RiskEngine,                                              │
│   Portfolio,                                               │
│   OrderProcessor,                                          │
│   ProtectionEngine)                                        │
│                                                            │
└───────────────────────────────────────────────────────────┘
```

### 3.2 SimulatedMatchingEngine（共享撮合逻辑）

Thread B 裁决：BacktestExecutor 和 PaperExecutor 共用同一个撮合引擎。

```python
class SimulatedMatchingEngine:
    """模拟撮合引擎：BacktestExecutor 和 PaperExecutor 共用"""

    def __init__(
        self,
        fill_model: FillModel,
        fee_model: FeeModel,
    ):
        self._fill_model = fill_model
        self._fee_model = fee_model
        self._pending_orders: dict[str, Order] = {}
        self._venue_order_counter: int = 0

    def submit_order(self, order: Order, best_bid: Decimal, best_ask: Decimal) -> list[OrderEvent]:
        """提交订单，返回生成的事件列表"""
        events = []

        # 生成 OrderSubmitted
        events.append(OrderSubmitted(
            client_order_id=order.client_order_id,
            ts_event=order.ts_init,
            ts_init=order.ts_init,
        ))

        # 生成 OrderAccepted
        venue_id = self._generate_venue_order_id()
        events.append(OrderAccepted(
            client_order_id=order.client_order_id,
            venue_order_id=venue_id,
            ts_event=order.ts_init,
            ts_init=order.ts_init,
        ))

        # 市价单立即成交
        if order.order_type == OrderType.MARKET:
            fill_events = self._fill_order(order, best_bid, best_ask, order.ts_init)
            events.extend(fill_events)
        else:
            # 限价单/止损单进入挂单队列
            self._pending_orders[order.client_order_id] = order

        return events

    def check_pending_orders(
        self, price: Decimal, ts: int
    ) -> list[OrderEvent]:
        """价格更新时检查挂单是否触发"""
        events = []
        filled_ids = []

        for order_id, order in self._pending_orders.items():
            if self._should_trigger(order, price):
                fill_events = self._fill_order(
                    order, price, price, ts
                )
                events.extend(fill_events)
                filled_ids.append(order_id)

        for oid in filled_ids:
            del self._pending_orders[oid]

        return events

    def _fill_order(
        self, order, best_bid, best_ask, ts
    ) -> list[OrderEvent]:
        """生成成交事件"""
        fill_price = self._fill_model.get_fill_price(order, best_bid, best_ask)
        fill_qty = self._fill_model.get_fill_quantity(order, order.quantity)
        commission = self._fee_model.calculate(fill_price, fill_qty)

        return [OrderFilled(
            client_order_id=order.client_order_id,
            venue_order_id=order.venue_order_id,
            trade_id=self._generate_trade_id(),
            order_side=order.side,
            last_qty=fill_qty,
            last_px=fill_price,
            commission=commission,
            position_id=order.position_id,
            ts_event=ts,
            ts_init=ts,
        )]

    def _should_trigger(self, order: Order, price: Decimal) -> bool:
        """判断限价单/止损单是否应触发"""
        if order.order_type == OrderType.LIMIT:
            if order.side == "BUY" and price <= order.price:
                return self._fill_model.is_limit_filled()
            if order.side == "SELL" and price >= order.price:
                return self._fill_model.is_limit_filled()
        elif order.order_type == OrderType.STOP:
            if order.side == "BUY" and price >= order.stop_price:
                return True
            if order.side == "SELL" and price <= order.stop_price:
                return True
        return False


class BacktestExecutor(IExecutor):
    """回测执行器"""

    def __init__(self, clock: SimulatedClock, message_bus: MessageBus,
                 fill_model: FillModel, fee_model: FeeModel):
        super().__init__(message_bus)
        self._clock = clock
        self._matching_engine = SimulatedMatchingEngine(fill_model, fee_model)

    def submit_order(self, order: Order) -> None:
        ts = self._clock.timestamp_ms()
        events = self._matching_engine.submit_order(
            order, self._best_bid, self._best_ask
        )
        for event in events:
            self._emit_event(event)

    def on_price_update(self, price: Decimal, ts: int) -> None:
        self._best_bid = price
        self._best_ask = price
        events = self._matching_engine.check_pending_orders(price, ts)
        for event in events:
            self._emit_event(event)


class PaperExecutor(IExecutor):
    """模拟盘执行器：真实行情 + 模拟撮合"""

    def __init__(self, clock: SystemClock, message_bus: MessageBus,
                 fill_model: FillModel, fee_model: FeeModel):
        super().__init__(message_bus)
        self._clock = clock
        self._matching_engine = SimulatedMatchingEngine(fill_model, fee_model)

    def submit_order(self, order: Order) -> None:
        ts = self._clock.timestamp_ms()
        events = self._matching_engine.submit_order(
            order, self._best_bid, self._best_ask
        )
        for event in events:
            self._emit_event(event)
```

### 3.3 模式切换机制

模式通过启动配置决定，不支持运行时热切换（安全考虑）：

```python
class TradingContext:
    """交易上下文：根据运行模式组装组件"""

    def __init__(self, mode: str, config: dict):
        self.mode = mode  # "live" | "backtest" | "paper"

        if mode == "live":
            self.clock = SystemClock()
            self.executor = LiveExecutor(self.clock, self.message_bus)
            self.data_source = MarketDataAdapter(config["exchange"])
            self.state_manager = RedisStateManager(config["redis"])

        elif mode == "backtest":
            self.clock = SimulatedClock(config["start_time"])
            self.executor = BacktestExecutor(
                self.clock, self.message_bus,
                fill_model=self._create_fill_model(config),
                fee_model=FeeModel(config["fee"]),
            )
            self.data_source = HistoricalDataSource(config["data_dir"], self.clock)
            self.state_manager = NullStateManager()

        elif mode == "paper":
            self.clock = SystemClock()
            self.executor = PaperExecutor(
                self.clock, self.message_bus,
                fill_model=self._create_fill_model(config),
                fee_model=FeeModel(config["fee"]),
            )
            self.data_source = MarketDataAdapter(config["exchange"])
            self.state_manager = RedisStateManager(config["redis"])

        # 核心引擎：所有模式完全相同的实例化
        self.message_bus = MessageBus()
        self.data_engine = DataEngine(self.message_bus, self.clock)
        self.signal_engine = SignalEngine(self.message_bus, self.clock)
        self.risk_engine = RiskEngine(self.message_bus, self.clock, config["risk"])
        self.portfolio = Portfolio(self.message_bus, self.clock)
        self.order_processor = OrderProcessor(
            self.message_bus, self.state_manager, Cache()
        )
        self.protection_engine = ProtectionEngine(self.message_bus, self.clock)
```

---

## 四、代码模块结构

### 4.1 目录结构

```
ztrade/
├── __init__.py
├── __main__.py                     # CLI 入口
│
├── core/                           # 核心共享模块（回测/实盘/Paper 完全相同）
│   ├── __init__.py
│   ├── events/
│   │   ├── __init__.py
│   │   ├── order.py                # OrderEvent 全套定义 (10种)
│   │   ├── position.py             # PositionEvent (3种)
│   │   └── signal.py               # SignalEvent + SignalRejectedEvent
│   ├── entities/
│   │   ├── __init__.py
│   │   ├── order.py                # Order 实体 + apply() + 状态机
│   │   ├── position.py             # Position 实体 + apply()
│   │   └── candle.py               # Candle 数据模型
│   ├── engine/
│   │   ├── __init__.py
│   │   ├── data_engine.py          # DataEngine
│   │   ├── signal_engine.py        # SignalEngine
│   │   ├── risk_engine.py          # RiskEngine
│   │   ├── execution_engine.py     # ExecutionEngine
│   │   ├── order_processor.py      # OrderProcessor (ADR-018)
│   │   ├── protection_engine.py    # ProtectionEngine (ADR-015)
│   │   └── portfolio.py            # Portfolio
│   ├── strategy/
│   │   ├── __init__.py
│   │   └── base.py                 # Strategy 基类
│   ├── interfaces/
│   │   ├── __init__.py
│   │   ├── clock.py                # IClock 接口
│   │   ├── data_source.py          # IDataSource 接口
│   │   ├── executor.py             # IExecutor 接口
│   │   ├── state_manager.py        # IStateManager 接口
│   │   └── message_bus.py          # MessageBus (单一实现)
│   ├── models/
│   │   ├── __init__.py
│   │   ├── fill_model.py           # FillModel 基类 + 预置模型
│   │   └── fee_model.py            # FeeModel
│   └── cache.py                    # Cache 层
│
├── backtest/                       # 回测专用模块
│   ├── __init__.py
│   ├── engine.py                   # BacktestEngine (编排器)
│   ├── runner.py                   # BacktestRunner (多策略并行)
│   ├── executor.py                 # BacktestExecutor
│   ├── matching_engine.py          # SimulatedMatchingEngine (与 Paper 共享)
│   ├── clock.py                    # SimulatedClock
│   ├── data_source.py              # HistoricalDataSource
│   ├── state_manager.py            # NullStateManager
│   ├── metrics.py                  # BacktestMetrics + MetricsCalculator
│   ├── report.py                   # ReportGenerator
│   └── event_writer.py             # EventWriter (JSONL 持久化)
│
├── live/                           # 实盘专用模块
│   ├── __init__.py
│   ├── node.py                     # TradingNode (实盘启动编排)
│   ├── executor.py                 # LiveExecutor
│   ├── clock.py                    # SystemClock
│   ├── state_manager.py            # RedisStateManager
│   ├── command_handler.py          # CommandHandler
│   ├── connection_manager.py       # ConnectionManager (重连逻辑)
│   └── adapters/
│       ├── __init__.py
│       ├── base.py                 # 交易所适配器基类
│       ├── binance.py              # Binance 适配器
│       ├── okx.py                  # OKX 适配器
│       └── bybit.py                # Bybit 适配器
│
├── paper/                          # Paper Trading 专用模块
│   ├── __init__.py
│   ├── node.py                     # PaperTradingNode
│   └── executor.py                 # PaperExecutor
│
├── data/                           # 数据工具
│   ├── __init__.py
│   ├── downloader.py               # 历史数据下载工具
│   ├── candle_aggregator.py        # K线聚合器
│   └── parquet_io.py               # Parquet 读写
│
├── config/                         # 配置管理
│   ├── __init__.py
│   ├── loader.py                   # 三层配置加载器
│   └── schema.py                   # 配置校验 schema
│
├── notification/                   # 通知模块（新增）
│   ├── __init__.py
│   ├── interface.py                # INotifier 接口
│   ├── telegram.py                 # TelegramNotifier（实盘/Paper）
│   └── null.py                     # NullNotifier（回测）
│
├── context.py                      # TradingContext (模式组装)
│
└── strategies/                     # 用户策略目录
    ├── __init__.py
    └── examples/
        ├── trend_following.py      # 趋势跟踪策略示例
        └── grid_trading.py         # 网格策略示例
```

### 4.2 核心抽象类与接口

```python
# ztrade/core/interfaces/clock.py
from abc import ABC, abstractmethod
from datetime import datetime

class IClock(ABC):
    @abstractmethod
    def now(self) -> datetime:
        """获取当前时间（UTC）"""
        pass

    @abstractmethod
    def timestamp_ms(self) -> int:
        """获取当前时间戳（毫秒）"""
        pass


# ztrade/core/interfaces/executor.py
from abc import ABC, abstractmethod

class IExecutor(ABC):
    def __init__(self, message_bus: MessageBus):
        self._message_bus = message_bus

    @abstractmethod
    def submit_order(self, order: Order) -> None:
        """提交订单，通过 MessageBus 发送 OrderEvent"""
        pass

    @abstractmethod
    def cancel_order(self, order_id: str) -> None:
        """取消订单"""
        pass

    def _emit_event(self, event: OrderEvent) -> None:
        """发送事件到 OrderProcessor"""
        self._message_bus.send("OrderProcessor.process", event)


# ztrade/core/interfaces/state_manager.py
from abc import ABC, abstractmethod

class IStateManager(ABC):
    @abstractmethod
    def sync_order(self, order: Order) -> None:
        pass

    @abstractmethod
    def sync_position(self, position: Position) -> None:
        pass

    @abstractmethod
    def broadcast_event(self, event) -> None:
        pass


# ztrade/core/interfaces/data_source.py
from abc import ABC, abstractmethod
from typing import Callable

class IDataSource(ABC):
    @abstractmethod
    def subscribe(self, symbol: str, interval: str, callback: Callable) -> None:
        pass

    @abstractmethod
    def get_history(self, symbol: str, interval: str, start: int, end: int) -> list:
        pass

    @abstractmethod
    def close(self) -> None:
        pass


# ztrade/core/strategy/base.py
from abc import ABC, abstractmethod

class Strategy(ABC):
    """策略基类：所有用户策略必须继承"""

    def __init__(self, config: dict, clock: IClock, message_bus: MessageBus):
        self._config = config
        self.clock = clock              # 策略通过 self.clock 获取时间
        self._message_bus = message_bus
        self._warmup = False

    @abstractmethod
    def on_bar(self, candle: Candle) -> Signal | None:
        """K线回调：计算指标，生成信号"""
        pass

    def on_order_event(self, event: OrderEvent) -> None:
        """订单事件回调（可选重写）"""
        pass

    def on_position_event(self, event: PositionEvent) -> None:
        """持仓事件回调（可选重写）"""
        pass

    def on_signal_rejected(self, event: SignalRejectedEvent) -> None:
        """信号被拒回调（可选重写）"""
        pass
```

### 4.3 依赖注入方案

采用**构造函数注入** + **TradingContext 工厂**模式：

```python
class TradingContext:
    """工厂类：根据运行模式组装所有组件的依赖关系"""

    @staticmethod
    def create(mode: str, config: dict) -> "TradingContext":
        ctx = TradingContext()

        # 1. 基础设施组件（按模式不同）
        ctx.clock = _create_clock(mode, config)
        ctx.message_bus = MessageBus()
        ctx.state_manager = _create_state_manager(mode, config)
        ctx.data_source = _create_data_source(mode, config, ctx.clock)

        # 2. 共享模型
        fill_model = _create_fill_model(config) if mode != "live" else None
        fee_model = FeeModel(config.get("fee", {}))

        # 3. 执行器（按模式不同）
        ctx.executor = _create_executor(mode, config, ctx.clock,
                                         ctx.message_bus, fill_model, fee_model)

        # 4. 核心引擎（所有模式完全相同）
        ctx.cache = Cache()
        ctx.data_engine = DataEngine(ctx.message_bus, ctx.clock)
        ctx.signal_engine = SignalEngine(ctx.message_bus, ctx.clock)
        ctx.risk_engine = RiskEngine(ctx.message_bus, ctx.clock, config["risk"])
        ctx.portfolio = Portfolio(ctx.message_bus, ctx.clock)
        ctx.order_processor = OrderProcessor(
            ctx.message_bus, ctx.state_manager, ctx.cache
        )
        ctx.protection_engine = ProtectionEngine(ctx.message_bus, ctx.clock)

        # 5. 注册 MessageBus 订阅
        _register_subscriptions(ctx)

        return ctx
```

**依赖关系图**：

```
IClock ──────────────────────────────┐
IDataSource ─────────────────────┐   │
IExecutor ───────────────────┐   │   │
IStateManager ───────────┐   │   │   │
                         │   │   │   │
                         ▼   ▼   ▼   ▼
                    ┌─────────────────────┐
                    │   TradingContext     │
                    │   (工厂 + 容器)      │
                    └──────────┬──────────┘
                               │
              ┌────────────────┼────────────────┐
              ▼                ▼                ▼
         DataEngine     OrderProcessor     Portfolio
         SignalEngine   ProtectionEngine
         RiskEngine
              │
              ▼
          Strategy
```

---

## 五、Thread B 裁决事项汇总

以下设计决策已经过跨角色讨论并由 team-lead 正式裁决：

| # | 决策 | 状态 |
|---|------|------|
| 1 | MessageBus 单一实现，不分 Backtest/Live | 已裁决 |
| 2 | 回测用 NullStateManager（空对象模式） | 已裁决 |
| 3 | SimulatedMatchingEngine 被 BacktestExecutor 和 PaperExecutor 共享 | 已裁决 |
| 4 | RiskEngine 参数化而非分支化，禁止 `if mode == BACKTEST` | 已裁决 |
| 5 | 偏差容忍度：L1=0偏差, L2信号>99.5%, L3 PnL<5%/月 | 已裁决 |
| 6 | 4层 Clock 泄漏防护：Lint + IClock扩展 + DI + PR checklist | 已裁决 |
| 7 | 回测框架处理 SignalRejectedEvent，统计信号被拒率 | 已确认 |
| 8 | 配置快照扩展：含 git hash、FillModel/FeeModel 参数、风控规则 | 与验证工程师共识 |
| 9 | 测试中 FillModel 分层：L1-L2 用 BestPrice, L3 用 Slippage | 与验证工程师共识 |
| 10 | 随机种子固定：测试必须可重复 | 与验证工程师共识 |

---

## 六、AI 可观测性接口

回测和执行模块暴露给 AI Agent 的指标（通过 MessageBus 事件 + Redis 状态）：

| 模块 | 指标 | Redis Key / Topic | AI 用途 |
|------|------|-------------------|---------|
| 回测 | BacktestMetrics 全套 | events.backtest.result | 策略质量评估 |
| 回测 | signal_rejection_rate | events.backtest.result | 策略-风控匹配度 |
| 回测 | 参数敏感性矩阵 | events.backtest.sensitivity | 过拟合检测 |
| 执行 | 滑点均值/P99 | state:{exchange}:execution_quality | 执行健康度 |
| 执行 | 事件队列深度 | state:{exchange}:event_queue_depth | 系统背压 |
| 执行 | 订单拒绝率/取消率 | state:{exchange}:order_stats | 异常模式检测 |
| 执行 | 回测-实盘偏差率 | state:{exchange}:deviation | 策略退化预警 |
