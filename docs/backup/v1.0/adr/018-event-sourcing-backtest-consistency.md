# ADR-018: 事件溯源与回测一致性

## 状态
已采纳 | 2025-12-05

## 背景
v7 架构已通过接口抽象（IDataSource, IExecutor, IClock, IMessageBus）实现回测与实盘的模式切换。但存在以下问题：

1. **回测与实盘行为不一致**：BacktestExecutor 直接修改 Order/Position 状态，而实盘通过交易所事件更新，两者路径不同
2. **无事件记录**：Order/Position 状态变化没有事件记录，无法追溯和重现
3. **调试困难**：回测出问题时，无法精确重现订单状态变化过程

## 决策
基于 NautilusTrader 事件溯源模式，在 v7 框架基础上增强，引入事件溯源机制。

---

# 完整设计方案

## 1. 改进目标
在保持 v7 现有架构（IDataSource, IExecutor, IClock, IMessageBus）的基础上，引入事件溯源机制：
* **统一事件类型**：回测与实盘共用相同的 OrderEvent/PositionEvent 定义
* **事件驱动更新**：Order/Position 状态通过 apply(event) 更新
* **回测一致性保证**：回测和实盘使用完全相同的事件处理流程

## 2. 与 v7 架构的关系

### 2.1 保持不变的部分
* 五层架构（用户层、服务层、共享层、交易层、交易所层）
* Trading Node 进程隔离原则
* Redis 数据流（状态上报、命令下发、配置同步、事件广播）
* 接口抽象：IDataSource, IClock, IMessageBus
* 共用核心引擎：DataEngine, SignalEngine, RiskEngine, Portfolio
* 回测专用组件：HistoricalDataSource, SimulatedClock, FeeModel, ReportGenerator

### 2.2 调整的部分
* **IExecutor 接口**：增加事件输出能力
* **ExecutionEngine**：扩展职责，增加统一事件处理
* **Order/Position 模型**：增加 apply() 方法和事件列表
* **BacktestExecutor**：改为输出标准事件
* **ExecutionAdapter**：改为输出标准事件

### 2.3 改进后的架构图

```
┌──────────────────────────────────────────────────────────────────────────┐
│                            Trading Node (改进后)                          │
├──────────────────────────────────────────────────────────────────────────┤
│                                                                           │
│  ┌────────────────────────────────────────────────────────────────────┐  │
│  │                         MessageBus                                  │  │
│  │                    (事件 + 命令 统一总线)                            │  │
│  └────────────────────────────────────────────────────────────────────┘  │
│       │            │            │            │            │               │
│       ▼            ▼            ▼            ▼            ▼               │
│  ┌─────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐        │
│  │  Data   │ │  Signal  │ │   Risk   │ │Execution │ │Portfolio │        │
│  │ Engine  │ │  Engine  │ │  Engine  │ │  Engine  │ │          │        │
│  └─────────┘ └──────────┘ └──────────┘ └────┬─────┘ └────┬─────┘        │
│                                              │            │               │
│                                              │   ┌────────┘               │
│                                              ▼   ▼                        │
│                                    ┌─────────────────────┐               │
│                                    │   OrderProcessor    │  ← 新增       │
│                                    │ (统一事件处理入口)  │               │
│                                    └──────────┬──────────┘               │
│                                               │                          │
│                              ┌────────────────┼────────────────┐         │
│                              ▼                ▼                ▼         │
│                        Order.apply()   Position.apply()   Cache.update() │
│                                                                           │
│  ┌──────────────────────────────────────────────────────────────────┐    │
│  │                     IExecutor 实现层                              │    │
│  │                                                                   │    │
│  │   【实盘】              【回测】              【模拟盘】           │    │
│  │   ExecutionAdapter      BacktestExecutor      PaperExecutor       │    │
│  │        │                      │                    │              │    │
│  │        └──────────────────────┼────────────────────┘              │    │
│  │                               ▼                                   │    │
│  │                    输出标准 OrderEvent                            │    │
│  │                      发送到 OrderProcessor                        │    │
│  └──────────────────────────────────────────────────────────────────┘    │
│                                                                           │
└──────────────────────────────────────────────────────────────────────────┘
```

## 3. 回测数据流对比

### 3.1 v7 原有数据流

```
HistoricalDataSource → SimulatedClock → DataEngine → SignalEngine
                                                             │
                                                             ▼
 RiskEngine ← BacktestExecutor ←────────────────────────┘
     │               │
     │               ▼
     │          直接修改 Order/Position  ← 问题：无事件记录
     │               │
     ▼               ▼
 Portfolio ←───────┘
```

### 3.2 改进后数据流

```
HistoricalDataSource → SimulatedClock → DataEngine → SignalEngine
                                                             │
                                                             ▼
                                                        RiskEngine
                                                             │
                                                             ▼
                                                    BacktestExecutor
                                                             │
                                                             ▼
                                                  生成标准 OrderEvent
                                                             │
                                                             ▼
                                            ┌───────────────────┐
                                            │  OrderProcessor    │
                                            │  .process(event)   │
                                            └─────────┬─────────┘
                                                      │
                                 ┌───────────────────┼───────────────────┐
                                 ▼                   ▼                   ▼
                           Order.apply()      Position.apply()    MessageBus.publish()
                                 │                   │                   │
                                 ▼                   ▼                   ▼
                             Cache.update()    Portfolio.on_event()   Strategy.on_event()
```

## 4. 事件类型定义

### 4.1 订单事件（OrderEvent）

```python
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Optional
import uuid

@dataclass
class OrderEvent:
    """订单事件基类"""
    event_id: str                    # UUID
    client_order_id: str             # 本地订单ID (Z-Trade生成)
    venue_order_id: Optional[str]    # 交易所订单ID (可空，交易所返回后填充)
    instrument_id: str               # 交易对 (e.g., "BTCUSDT")
    strategy_id: str                 # 策略ID
    ts_event: int                    # 事件发生时间戳 (ms)
    ts_init: int                     # 事件创建时间戳 (ms)

    @staticmethod
    def generate_event_id() -> str:
        return str(uuid.uuid4())

# 具体事件类型 (10种)
OrderInitialized   # 订单创建 (本地)
OrderDenied        # 风控拒绝 (本地)
OrderSubmitted     # 已提交到交易所
OrderAccepted      # 交易所已接受
OrderRejected      # 交易所拒绝
OrderFilled        # 成交 (含部分成交)
OrderCanceled      # 已取消
OrderExpired       # 已过期
OrderUpdated       # 订单已修改
OrderCancelRejected # 取消被拒绝
```

### 4.2 持仓事件（PositionEvent）

```python
PositionOpened     # 持仓开启
PositionChanged    # 持仓变更
PositionClosed     # 持仓关闭
```

### 4.3 OrderFilled 事件详细字段

```python
@dataclass
class OrderFilled(OrderEvent):
    trade_id: str          # 成交ID
    order_side: str        # BUY/SELL
    last_qty: Decimal      # 本次成交数量
    last_px: Decimal       # 本次成交价格
    commission: Decimal    # 手续费
    position_id: str       # 关联的持仓ID
```

## 5. Order 实体设计

### 5.1 状态机

```python
class OrderStatus(Enum):
    INITIALIZED = "INITIALIZED"  # 已创建
    DENIED = "DENIED"            # 风控拒绝
    SUBMITTED = "SUBMITTED"      # 已提交
    ACCEPTED = "ACCEPTED"        # 已接受
    PARTIALLY_FILLED = "PARTIALLY_FILLED"  # 部分成交
    FILLED = "FILLED"            # 完全成交
    CANCELED = "CANCELED"        # 已取消
    EXPIRED = "EXPIRED"          # 已过期
    REJECTED = "REJECTED"        # 被拒绝

# 状态转换表
ORDER_STATE_TABLE = {
    (INITIALIZED, OrderDenied): DENIED,
    (INITIALIZED, OrderSubmitted): SUBMITTED,
    (SUBMITTED, OrderAccepted): ACCEPTED,
    (SUBMITTED, OrderRejected): REJECTED,
    (ACCEPTED, OrderFilled): PARTIALLY_FILLED or FILLED,
    (ACCEPTED, OrderCanceled): CANCELED,
    (ACCEPTED, OrderExpired): EXPIRED,
    (PARTIALLY_FILLED, OrderFilled): PARTIALLY_FILLED or FILLED,
    (PARTIALLY_FILLED, OrderCanceled): CANCELED,
    # ... 完整定义
}
```

### 5.2 Order 类

```python
class Order:
    def __init__(self, init_event: OrderInitialized):
        self._events: list[OrderEvent] = [init_event]
        self._status = OrderStatus.INITIALIZED
        # ... 其他字段
    
    def apply(self, event: OrderEvent) -> None:
        """应用事件更新状态（事件溯源核心）"""
        # 1. 验证状态转换合法性
        new_status = ORDER_STATE_TABLE.get((self._status, type(event)))
        if new_status is None:
            raise InvalidStateTransition(...)
        
        # 2. 更新状态
        self._status = new_status
        self._events.append(event)
        
        # 3. 更新具体字段
        if isinstance(event, OrderFilled):
            self._filled_qty += event.last_qty
            self._avg_px = self._calculate_avg_px()
        elif isinstance(event, OrderCanceled):
            self._canceled_at = event.ts_event
        # ...
    
    @property
    def is_closed(self) -> bool:
        return self._status in (FILLED, CANCELED, REJECTED, EXPIRED, DENIED)
```

## 6. Position 实体设计

```python
class Position:
    def __init__(self, instrument_id: str, opening_fill: OrderFilled):
        self._events: list[OrderFilled] = []
        self._instrument_id = instrument_id
        self.apply(opening_fill)
    
    def apply(self, fill: OrderFilled) -> None:
        """应用成交事件更新持仓"""
        self._events.append(fill)
        
        # 计算新数量
        if fill.order_side == self._side:
            # 加仓
            self._quantity += fill.last_qty
            self._avg_entry_price = self._calculate_avg_entry()
        else:
            # 减仓
            self._quantity -= fill.last_qty
            self._realized_pnl += self._calculate_pnl(fill)
        
        # 更新状态
        if self._quantity == 0:
            self._is_closed = True
    
    @classmethod
    def from_events(cls, instrument_id: str, events: list[OrderFilled]):
        """从事件列表重建持仓（事件溯源恢复）"""
        if not events:
            return None
        position = cls(instrument_id, events[0])
        for event in events[1:]:
            position.apply(event)
        return position
```

## 7. OrderProcessor 设计

```python
class OrderProcessor:
    """订单事件处理器 - 回测和实盘共用"""
    
    def process(self, event: OrderEvent) -> None:
        """处理订单事件（统一入口）"""
        # 1. 查找订单
        order = self._cache.get_order(event.client_order_id)
        if order is None:
            self._log.error(f"Order not found: {event.client_order_id}")
            return
        
        # 2. 应用事件到订单
        try:
            order.apply(event)
        except InvalidStateTransition as e:
            self._log.warning(f"Invalid state transition: {e}")
            return
        
        # 3. 更新缓存
        self._cache.update_order(order)
        
        # 4. 处理成交
        if isinstance(event, OrderFilled):
            self._handle_fill(order, event)
        
        # 5. 发布事件
        self._message_bus.publish(f"events.order.{event.strategy_id}", event)
    
    def _handle_fill(self, order: Order, fill: OrderFilled) -> None:
        """处理成交事件 - 更新持仓"""
        position = self._cache.get_position(fill.position_id)
        
        if position is None:
            # 新开仓
            position = Position(fill.instrument_id, fill)
            self._cache.add_position(position)
            pos_event = PositionOpened(position, fill)
        elif position.is_closed:
            # 重新开仓
            position = Position(fill.instrument_id, fill)
            self._cache.add_position(position)
            pos_event = PositionOpened(position, fill)
        else:
            # 更新持仓
            position.apply(fill)
            self._cache.update_position(position)
            if position.is_closed:
                pos_event = PositionClosed(position, fill)
            else:
                pos_event = PositionChanged(position, fill)
        
        # 发布持仓事件
        self._message_bus.publish(f"events.position.{fill.strategy_id}", pos_event)
```

## 8. BacktestExecutor 设计

```python
class BacktestExecutor(IExecutor):
    """回测执行器 - 生成模拟事件"""
    
    def __init__(self, clock: SimulatedClock, message_bus: MessageBus):
        self._clock = clock
        self._message_bus = message_bus
        self._pending_orders: dict[str, Order] = {}  # 挂单
    
    def submit_order(self, command: SubmitOrder) -> None:
        """提交订单"""
        ts = self._clock.timestamp_ms()
        
        # 1. 生成 OrderSubmitted 事件
        submitted = OrderSubmitted(
            client_order_id=command.order.client_order_id,
            ts_event=ts,
            ts_init=ts,
        )
        self._message_bus.send("OrderProcessor.process", submitted)
        
        # 2. 模拟交易所响应
        accepted = OrderAccepted(
            client_order_id=command.order.client_order_id,
            venue_order_id=self._generate_venue_order_id(),
            ts_event=ts,
            ts_init=ts,
        )
        self._message_bus.send("OrderProcessor.process", accepted)
        
        # 3. 根据订单类型处理
        if command.order.order_type == OrderType.MARKET:
            self._fill_market_order(command.order, ts)
        else:
            self._pending_orders[command.order.client_order_id] = command.order
    
    def on_price_update(self, price: Decimal, ts: int) -> None:
        """价格更新时检查挂单"""
        for order_id, order in list(self._pending_orders.items()):
            if self._should_fill(order, price):
                self._fill_limit_order(order, price, ts)
                del self._pending_orders[order_id]
    
    def _fill_market_order(self, order: Order, ts: int) -> None:
        """市价单立即成交"""
        fill_price = self._get_current_price(order.side)
        self._generate_fill(order, fill_price, order.quantity, ts)
    
    def _generate_fill(self, order: Order, price: Decimal, qty: Decimal, ts: int) -> None:
        """生成成交事件"""
        fill = OrderFilled(
            client_order_id=order.client_order_id,
            venue_order_id=order.venue_order_id,
            trade_id=self._generate_trade_id(),
            order_side=order.side,
            last_qty=qty,
            last_px=price,
            commission=self._fee_model.calculate(price, qty),
            position_id=self._get_position_id(order),
            ts_event=ts,
            ts_init=ts,
        )
        # 关键：通过 MessageBus 发送到 OrderProcessor
        self._message_bus.send("OrderProcessor.process", fill)
```

## 9. 实盘执行器适配

```python
class LiveExecutor(IExecutor):
    """实盘执行器 - 转换交易所事件"""
    
    def on_order_update(self, raw_event: dict) -> None:
        """处理交易所订单更新"""
        # 转换为标准事件
        event = self._convert_to_order_event(raw_event)
        # 发送到统一处理入口
        self._message_bus.send("OrderProcessor.process", event)
    
    def _convert_to_order_event(self, raw: dict) -> OrderEvent:
        """将交易所原始数据转换为标准事件"""
        status = raw.get("status")
        if status == "NEW":
            return OrderAccepted(...)
        elif status == "FILLED" or status == "PARTIALLY_FILLED":
            return OrderFilled(...)
        elif status == "CANCELED":
            return OrderCanceled(...)
        # ...
```

## 10. 文件结构

```
ztrade/
├── core/
│   ├── events/
│   │   ├── __init__.py
│   │   ├── order.py         # OrderEvent 定义
│   │   └── position.py      # PositionEvent 定义
│   ├── entities/
│   │   ├── order.py         # Order 实体 + apply()
│   │   └── position.py      # Position 实体 + apply()
│   └── engine/
│       ├── execution.py     # ExecutionEngine
│       └── message_bus.py   # MessageBus
├── backtest/
│   ├── executor.py          # BacktestExecutor
│   ├── clock.py             # SimulatedClock
│   └── fee_model.py         # FeeModel
└── live/
    ├── executor.py          # LiveExecutor
    └── adapters/
        ├── binance.py       # Binance 适配器
        └── okx.py           # OKX 适配器
```

## 11. IExecutor 接口变化

### 11.1 v7 原有接口

```python
class IExecutor(ABC):
    @abstractmethod
    def submit_order(self, order: Order) -> None:
        """Submit order to venue"""
        pass
    
    @abstractmethod
    def cancel_order(self, order_id: str) -> None:
        """Cancel order"""
        pass
```

### 11.2 改进后接口

```python
class IExecutor(ABC):
    def __init__(self, message_bus: IMessageBus):
        self._message_bus = message_bus
    
    @abstractmethod
    def submit_order(self, order: Order) -> None:
        """Submit order to venue, emit OrderEvent via MessageBus"""
        pass
    
    @abstractmethod
    def cancel_order(self, order_id: str) -> None:
        """Cancel order, emit OrderCanceled/OrderCancelRejected via MessageBus"""
        pass
    
    def _emit_event(self, event: OrderEvent) -> None:
        """Send event to OrderProcessor"""
        self._message_bus.send("OrderProcessor.process", event)
```

**关键变化**：
* IExecutor 现在通过 MessageBus 输出标准 OrderEvent
* 不再直接修改 Order/Position 状态

## 12. 完整订单状态转换表

```python
# 状态转换表： (current_status, event_type) -> new_status
ORDER_STATE_TABLE = {
    # INITIALIZED 状态转换
    (OrderStatus.INITIALIZED, OrderDenied): OrderStatus.DENIED,
    (OrderStatus.INITIALIZED, OrderSubmitted): OrderStatus.SUBMITTED,
    
    # SUBMITTED 状态转换
    (OrderStatus.SUBMITTED, OrderAccepted): OrderStatus.ACCEPTED,
    (OrderStatus.SUBMITTED, OrderRejected): OrderStatus.REJECTED,
    
    # ACCEPTED 状态转换
    (OrderStatus.ACCEPTED, OrderFilled): "DYNAMIC",  # 根据 filled_qty 判断
    (OrderStatus.ACCEPTED, OrderCanceled): OrderStatus.CANCELED,
    (OrderStatus.ACCEPTED, OrderExpired): OrderStatus.EXPIRED,
    (OrderStatus.ACCEPTED, OrderUpdated): OrderStatus.ACCEPTED,
    
    # PARTIALLY_FILLED 状态转换
    (OrderStatus.PARTIALLY_FILLED, OrderFilled): "DYNAMIC",
    (OrderStatus.PARTIALLY_FILLED, OrderCanceled): OrderStatus.CANCELED,
    (OrderStatus.PARTIALLY_FILLED, OrderExpired): OrderStatus.EXPIRED,
}

def _determine_fill_status(order: Order, fill: OrderFilled) -> OrderStatus:
    """OrderFilled 后判断是 PARTIALLY_FILLED 还是 FILLED"""
    new_filled_qty = order.filled_qty + fill.last_qty
    if new_filled_qty >= order.quantity:
        return OrderStatus.FILLED
    else:
        return OrderStatus.PARTIALLY_FILLED
```

## 13. 与 v7 组件职责对比

| 组件 | v7 职责 | 改进后职责 | 变化 |
|------|---------|------------|------|
| ExecutionEngine | 订单发送、状态跟踪 | 订单发送、**事件处理**、状态跟踪 | 扩展 |
| Portfolio | 持仓管理、盈亏计算 | 持仓管理、盈亏计算 (订阅事件更新) | 轻微调整 |
| BacktestExecutor | 模拟撮合 | 模拟撮合 + **输出标准事件** | 扩展 |
| ExecutionAdapter | 订单 REST/WebSocket | 订单 REST/WebSocket + **输出标准事件** | 扩展 |
| Order | 数据模型 | 数据模型 + **apply() + 事件列表** | 重构 |
| Position | 数据模型 | 数据模型 + **apply() + 事件列表** | 重构 |
| OrderProcessor | 不存在 | **新增**：统一事件处理入口 | 新增 |

## 14. 兼容性检查清单

| 检查项 | 状态 | 备注 |
|--------|------|------|
| 五层架构 | ✅ 兼容 | 无变化 |
| Trading Node 进程隔离 | ✅ 兼容 | 无变化 |
| Redis 数据流 | ✅ 兼容 | 无变化 |
| IDataSource 接口 | ✅ 兼容 | 无变化 |
| IClock 接口 | ✅ 兼容 | 无变化 |
| IMessageBus 接口 | ✅ 兼容 | 无变化 |
| IExecutor 接口 | ⚠️ 需调整 | 增加 MessageBus 注入，输出事件 |
| DataEngine | ✅ 兼容 | 无变化 |
| SignalEngine | ✅ 兼容 | 无变化 |
| RiskEngine | ✅ 兼容 | 无变化 |
| ExecutionEngine | ⚠️ 需扩展 | 增加 process() 方法 |
| Portfolio | ⚠️ 轻微调整 | 订阅事件而非直接调用 |
| HistoricalDataSource | ✅ 兼容 | 无变化 |
| SimulatedClock | ✅ 兼容 | 无变化 |
| FeeModel | ✅ 兼容 | 无变化 |
| ReportGenerator | ✅ 兼容 | 无变化 |
| BacktestExecutor | ⚠️ 需改造 | 输出标准事件 |
| ExecutionAdapter | ⚠️ 需改造 | 输出标准事件 |

## 15. 实施优先级

| 优先级 | 任务 | 估时 | 依赖 |
|--------|------|------|------|
| P0 | 事件类型定义 (`core/events/`) | 1天 | 无 |
| P0 | Order 实体重构 (`core/entities/order.py`) | 2天 | 事件类型 |
| P0 | Position 实体重构 (`core/entities/position.py`) | 1天 | 事件类型 |
| P1 | OrderProcessor 实现 (`core/engine/order_processor.py`) | 2天 | Order/Position |
| P1 | BacktestExecutor 改造 (`backtest/executor.py`) | 2天 | OrderProcessor |
| P1 | 回测端到端测试 | 1天 | 上述全部 |
| P2 | ExecutionAdapter 改造 (`live/adapters/`) | 2天 | OrderProcessor |
| P2 | 实盘端到端测试 | 1天 | 上述全部 |

## 16. 预期收益

* **回测一致性**：回测和实盘使用完全相同的事件处理逻辑
* **可调试性**：可通过事件序列精确重现任意历史状态
* **状态可追溯**：Order/Position 的每次变化都有事件记录
* **代码复用**：OrderProcessor 只写一次，回测/实盘共用
* **状态恢复**：重启后可从事件重建 Order/Position 状态

---

## 17. 事件持久化设计

参考 NautilusTrader `StreamingFeatherWriter`，采用流式写入 + 文件轮转方案。

### 17.1 存储方案

```python
class EventWriter:
    """事件流式写入器"""
    
    def __init__(
        self,
        base_path: str,              # 存储目录
        flush_interval_ms: int = 1000,  # 刷盘间隔
        rotation_mode: str = "size",    # 轮转模式: size/interval/none
        max_file_size: int = 100 * 1024 * 1024,  # 100MB
    ):
        self._base_path = base_path
        self._writers: dict[str, Any] = {}  # event_type -> writer
    
    def write(self, event: OrderEvent | PositionEvent) -> None:
        """写入事件"""
        event_type = type(event).__name__
        writer = self._get_or_create_writer(event_type)
        writer.write(event.to_dict())
        self._check_flush()
        self._check_rotation(event_type)
```

### 17.2 存储格式

```
data/events/
├── order_events/
│   ├── 2025-01-01_001.jsonl    # JSON Lines 格式
│   ├── 2025-01-01_002.jsonl
│   └── ...
├── position_events/
│   └── ...
└── metadata.json                # 索引信息
```

### 17.3 事件恢复

```python
class EventReader:
    def load_order_events(self, client_order_id: str) -> list[OrderEvent]:
        """加载订单的所有事件"""
        pass
    
    def rebuild_order(self, client_order_id: str) -> Order:
        """从事件重建订单"""
        events = self.load_order_events(client_order_id)
        order = Order(events[0])  # OrderInitialized
        for event in events[1:]:
            order.apply(event)
        return order
```

---

## 18. FillModel 设计（滑点/部分成交）

参考 NautilusTrader 的 `FillModel`，提供可插拔的成交模型。

### 18.1 基类

```python
from abc import ABC, abstractmethod
from decimal import Decimal

class FillModel(ABC):
    """成交模型基类"""
    
    def __init__(
        self,
        prob_fill_on_limit: float = 1.0,  # 限价单成交概率
        prob_fill_on_stop: float = 1.0,   # 止损单成交概率
        prob_slippage: float = 0.0,       # 滑点概率
        random_seed: int | None = None,
    ):
        self.prob_fill_on_limit = prob_fill_on_limit
        self.prob_fill_on_stop = prob_fill_on_stop
        self.prob_slippage = prob_slippage
        if random_seed:
            random.seed(random_seed)
    
    @abstractmethod
    def get_fill_price(
        self,
        order: Order,
        best_bid: Decimal,
        best_ask: Decimal,
    ) -> Decimal:
        """计算成交价格"""
        pass
    
    @abstractmethod
    def get_fill_quantity(
        self,
        order: Order,
        available_qty: Decimal,
    ) -> Decimal:
        """计算成交数量（支持部分成交）"""
        pass
    
    def is_limit_filled(self) -> bool:
        return random.random() < self.prob_fill_on_limit
    
    def is_slipped(self) -> bool:
        return random.random() < self.prob_slippage
```

### 18.2 预置模型

```python
class BestPriceFillModel(FillModel):
    """最优价成交 - 理想情况"""
    
    def get_fill_price(self, order, best_bid, best_ask) -> Decimal:
        return best_ask if order.side == "BUY" else best_bid
    
    def get_fill_quantity(self, order, available_qty) -> Decimal:
        return order.quantity  # 全部成交


class SlippageFillModel(FillModel):
    """固定滑点模型"""
    
    def __init__(self, slippage_ticks: int = 1, **kwargs):
        super().__init__(**kwargs)
        self.slippage_ticks = slippage_ticks
    
    def get_fill_price(self, order, best_bid, best_ask) -> Decimal:
        tick_size = Decimal("0.01")  # 从 instrument 获取
        slippage = tick_size * self.slippage_ticks
        if order.side == "BUY":
            return best_ask + slippage
        else:
            return best_bid - slippage


class PartialFillModel(FillModel):
    """部分成交模型"""
    
    def __init__(self, max_fill_ratio: float = 0.5, **kwargs):
        super().__init__(**kwargs)
        self.max_fill_ratio = max_fill_ratio
    
    def get_fill_quantity(self, order, available_qty) -> Decimal:
        max_qty = order.quantity * Decimal(str(self.max_fill_ratio))
        return min(max_qty, available_qty, order.leaves_qty)


class VolumeAwareFillModel(FillModel):
    """成交量感知模型 - 根据市场深度决定滑点"""
    
    def __init__(self, impact_factor: float = 0.1, **kwargs):
        super().__init__(**kwargs)
        self.impact_factor = impact_factor
    
    def get_fill_price(self, order, best_bid, best_ask) -> Decimal:
        # 大单产生更大滑点
        impact = order.quantity * Decimal(str(self.impact_factor))
        if order.side == "BUY":
            return best_ask + impact
        else:
            return best_bid - impact
```

### 18.3 BacktestExecutor 集成

```python
class BacktestExecutor(IExecutor):
    def __init__(
        self,
        clock: SimulatedClock,
        message_bus: MessageBus,
        fill_model: FillModel | None = None,  # 可选成交模型
    ):
        self._fill_model = fill_model or BestPriceFillModel()
    
    def _fill_market_order(self, order: Order, ts: int) -> None:
        price = self._fill_model.get_fill_price(
            order, self._best_bid, self._best_ask
        )
        qty = self._fill_model.get_fill_quantity(
            order, order.quantity
        )
        self._generate_fill(order, price, qty, ts)
```

---

## 19. 并发处理设计

参考 NautilusTrader `LiveExecutionEngine`，采用事件队列 + 单线程消费模式。

### 19.1 架构

```
WebSocket 线程 1 ──┐
WebSocket 线程 2 ──┼──▶ asyncio.Queue ──▶ 单一消费者协程 ──▶ OrderProcessor
WebSocket 线程 N ──┘       (线程安全)        (保证顺序)
```

### 19.2 实现

```python
import asyncio
from asyncio import Queue

class LiveOrderProcessor:
    """实盘订单处理器 - 带并发控制"""
    
    def __init__(self, qsize: int = 10000):
        self._evt_queue: Queue = Queue(maxsize=qsize)
        self._evt_queue_task: asyncio.Task | None = None
    
    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self._evt_queue_task = loop.create_task(
            self._run_evt_queue(),
            name="order_event_processor"
        )
    
    def enqueue(self, event: OrderEvent) -> None:
        """线程安全入队（从 WebSocket 回调调用）"""
        try:
            self._evt_queue.put_nowait(event)
        except asyncio.QueueFull:
            self._log.warning(f"Event queue full, dropping: {event}")
    
    async def _run_evt_queue(self) -> None:
        """单线程消费 - 保证事件顺序"""
        while True:
            event = await self._evt_queue.get()
            if event is None:  # sentinel
                break
            try:
                self._process_event(event)
            except Exception as e:
                self._log.exception(f"Error processing event: {e}")
    
    def _process_event(self, event: OrderEvent) -> None:
        # 调用 OrderProcessor.process(event)
        pass
```

### 19.3 关键保证

| 保证 | 实现方式 |
|------|----------|
| 事件顺序 | 单一消费者协程 |
| 线程安全 | asyncio.Queue (线程安全) |
| 背压控制 | 队列容量限制 + 告警 |
| 优雅关闭 | sentinel 消息 |

---

## 20. 完整事件字段定义

### 20.1 OrderInitialized

```python
@dataclass
class OrderInitialized(OrderEvent):
    order_type: str             # MARKET/LIMIT/STOP/STOP_LIMIT
    side: str                   # BUY/SELL
    quantity: Decimal
    price: Decimal | None       # 限价单价格
    stop_price: Decimal | None  # 止损价格
    time_in_force: str          # GTC/IOC/FOK
    reduce_only: bool
    post_only: bool
```

### 20.2 OrderSubmitted

```python
@dataclass
class OrderSubmitted(OrderEvent):
    pass  # 仅继承基类字段
```

### 20.3 OrderAccepted

```python
@dataclass
class OrderAccepted(OrderEvent):
    venue_order_id: str  # 交易所订单ID
```

### 20.4 OrderRejected

```python
@dataclass
class OrderRejected(OrderEvent):
    reason: str  # 拒绝原因
```

### 20.5 OrderCanceled

```python
@dataclass
class OrderCanceled(OrderEvent):
    pass
```

### 20.6 OrderExpired

```python
@dataclass
class OrderExpired(OrderEvent):
    pass
```

### 20.7 OrderUpdated

```python
@dataclass
class OrderUpdated(OrderEvent):
    quantity: Decimal | None    # 新数量
    price: Decimal | None       # 新价格
```

### 20.8 OrderDenied

```python
@dataclass
class OrderDenied(OrderEvent):
    reason: str  # 风控拒绝原因
```

### 20.9 OrderCancelRejected

```python
@dataclass
class OrderCancelRejected(OrderEvent):
    reason: str  # 取消拒绝原因
```

### 20.10 PositionEvent 详细定义

```python
@dataclass
class PositionEvent:
    event_id: str
    position_id: str
    instrument_id: str
    strategy_id: str
    ts_event: int
    ts_init: int

@dataclass
class PositionOpened(PositionEvent):
    side: str              # LONG/SHORT
    quantity: Decimal
    avg_entry_price: Decimal
    opening_fill: OrderFilled

@dataclass
class PositionChanged(PositionEvent):
    side: str
    quantity: Decimal
    avg_entry_price: Decimal
    unrealized_pnl: Decimal
    trigger_fill: OrderFilled

@dataclass
class PositionClosed(PositionEvent):
    realized_pnl: Decimal
    closing_fill: OrderFilled
```

---

## 21. Bracket Order 事件原子性

### 21.1 方案

使用 `bracket_id` 关联主单和附属单，原子性通过事务保证。

```python
@dataclass
class OrderInitialized(OrderEvent):
    # ... 其他字段
    bracket_id: str | None = None  # Bracket Order 组ID
    parent_order_id: str | None = None  # 父订单ID
```

### 21.2 处理流程

```python
class OrderProcessor:
    def process(self, event: OrderEvent) -> None:
        if event.bracket_id:
            self._process_bracket_event(event)
        else:
            self._process_single_event(event)
    
    def _process_bracket_event(self, event: OrderEvent) -> None:
        # 获取 bracket 内所有订单
        bracket_orders = self._cache.get_bracket_orders(event.bracket_id)
        
        # 原子性更新
        with self._cache.transaction():
            for order in bracket_orders:
                if self._should_update(order, event):
                    order.apply(event)
                    self._cache.update_order(order)
```

---

## 22. 迁移方案

### 22.1 分阶段迁移

| 阶段 | 内容 | 风险 |
|------|------|------|
| 1. 并行运行 | 新旧逻辑同时运行，新逻辑只记录不生效 | 低 |
| 2. 对比验证 | 比较新旧逻辑输出，确认一致性 | 低 |
| 3. 灰度切换 | 部分策略使用新逻辑 | 中 |
| 4. 全量切换 | 所有策略使用新逻辑 | 中 |
| 5. 清理旧代码 | 移除旧逻辑 | 低 |

### 22.2 兼容性保证

```python
class BacktestExecutor:
    def __init__(self, use_event_sourcing: bool = True):
        self._use_event_sourcing = use_event_sourcing
    
    def _fill_order(self, order, price, qty, ts):
        if self._use_event_sourcing:
            # 新逻辑：生成事件
            fill = OrderFilled(...)
            self._message_bus.send("OrderProcessor.process", fill)
        else:
            # 旧逻辑：直接修改
            order.filled_qty += qty
            order.status = OrderStatus.FILLED
```

---

## 替代方案

### 方案 A：保持现状
- 优点：无需改动
- 缺点：回测一致性无法保证，调试困难

### 方案 B：完整事件溯源（类似 NautilusTrader）
- 优点：功能完整，支持纳秒级时间戳
- 缺点：复杂度过高，不适合 Z-Trade 规模

### 方案 C：简化事件溯源（本方案）
- 优点：平衡复杂度与收益，适合项目规模
- 缺点：功能不如完整方案丰富

**选择方案 C**。

## 参考

- NautilusTrader 事件溯源设计（`nautilus_trader/model/orders/base.pyx`）
- NautilusTrader 回测引擎（`nautilus_trader/backtest/engine.pyx`）
- VNPY 简化事件模式
