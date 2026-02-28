# ADR-018 补充设计 #1: MessageBus 事件路由

## 状态
讨论中 | 2025-12-06

## 背景
ADR-018 引入了事件溯源机制，需要明确事件在进程内如何路由，以及与 v7 现有的 Redis 跨进程通信如何协调。

---

## 1. 两层通信机制

| 层级 | 机制 | 场景 | 延迟 |
|------|------|------|------|
| 进程内 | MessageBus | 引擎间事件传递 | <1ms |
| 跨进程 | Redis Pub/Sub | Node → WebAPI | <5ms |

```
┌─────────────────────────────────────────────────────────────┐
│                      Trading Node                            │
│                                                              │
│  ┌─────────────────────────────────────────────────────┐    │
│  │                   MessageBus                         │    │
│  │                 (进程内同步调用)                      │    │
│  └─────────────────────────────────────────────────────┘    │
│       │           │           │           │                  │
│       ▼           ▼           ▼           ▼                  │
│   SignalEngine  RiskEngine  Portfolio  ProtectionEngine      │
│                                                              │
│  ┌─────────────────────────────────────────────────────┐    │
│  │                  StateManager                        │    │
│  │            (状态同步 + 跨进程广播)                    │    │
│  └──────────────────────┬──────────────────────────────┘    │
└─────────────────────────┼────────────────────────────────────┘
                          │
                          ▼
                   ┌─────────────┐
                   │    Redis    │
                   │  state:*    │ ← 状态存储
                   │  pub:*      │ ← 事件广播
                   └──────┬──────┘
                          │
                          ▼
                   ┌─────────────┐
                   │   WebAPI    │
                   └─────────────┘
```

---

## 2. MessageBus 详细设计

```python
class MessageBus:
    """进程内事件总线"""
    
    def __init__(self):
        self._handlers: dict[str, list[Callable]] = {}
        self._log = get_logger("MessageBus")
    
    def register(self, topic: str, handler: Callable) -> None:
        """
        注册事件处理器
        
        Args:
            topic: 事件主题
            handler: 处理函数，签名 (event: Any) -> None
        """
        if topic not in self._handlers:
            self._handlers[topic] = []
        self._handlers[topic].append(handler)
        self._log.debug(f"Registered handler for topic: {topic}")
    
    def unregister(self, topic: str, handler: Callable) -> None:
        """注销处理器"""
        if topic in self._handlers:
            self._handlers[topic].remove(handler)
    
    def publish(self, topic: str, event: Any) -> None:
        """
        发布事件（同步调用所有订阅者）
        
        异常处理策略：
        - 单个 handler 异常不影响其他 handler
        - 记录错误日志，继续执行
        """
        handlers = self._handlers.get(topic, [])
        if not handlers:
            self._log.warning(f"No handlers for topic: {topic}")
            return
        
        for handler in handlers:
            try:
                handler(event)
            except Exception as e:
                self._log.error(
                    f"Handler {handler.__name__} failed for {topic}: {e}",
                    exc_info=True
                )
                # 继续执行其他 handler
    
    def send(self, endpoint: str, message: Any) -> None:
        """
        点对点发送（语义上等同于 publish，但期望只有一个接收者）
        
        endpoint 格式: "ComponentName.method"
        """
        self.publish(endpoint, message)
```

---

## 3. Topic 命名规范

**选择方案**：`events.{domain}.{strategy_id}`

| Topic 模式 | 发布者 | 订阅者 | 示例 |
|-----------|--------|--------|------|
| `events.order.{strategy_id}` | OrderProcessor | SignalEngine, ProtectionEngine | `events.order.btc_trend` |
| `events.position.{strategy_id}` | OrderProcessor | Portfolio, SignalEngine | `events.position.btc_trend` |
| `commands.order.{strategy_id}` | RiskEngine | ExecutionEngine | `commands.order.btc_trend` |

**通配符支持**（可选）：
```python
# 订阅所有策略的订单事件
message_bus.register("events.order.*", monitor_handler)
```

**为什么按 strategy_id 而非 event_type**：
- 策略只关心自己的事件，避免不必要的过滤
- 与 v7 设计一致（每个策略管理自己的交易对）
- 监控场景通过通配符订阅全部

---

## 4. 事件顺序保证

| 场景 | 保证机制 |
|------|----------|
| 同一订单的事件序列 | 同步调用，天然有序 |
| 不同订单的并发 | 单线程处理，FIFO |
| 实盘 WebSocket 回调 | 入队后单线程消费（见下文） |

**实盘场景的异步入口**：

```python
class ExecutionEngine:
    def __init__(self, message_bus: MessageBus):
        self._message_bus = message_bus
        self._event_queue: queue.Queue = queue.Queue()
        self._processor_thread: Thread = None
    
    def start(self):
        """启动事件处理线程"""
        self._processor_thread = Thread(target=self._process_loop, daemon=True)
        self._processor_thread.start()
    
    def on_ws_message(self, raw_data: dict):
        """WebSocket 回调（可能在不同线程）"""
        event = self._parse_event(raw_data)
        self._event_queue.put(event)  # 线程安全入队
    
    def _process_loop(self):
        """单线程消费，保证顺序"""
        while True:
            event = self._event_queue.get()
            if event is None:  # 停止信号
                break
            self._message_bus.send("OrderProcessor.process", event)
```

**回测场景**：
- 不需要队列，直接同步调用
- SimulatedClock 控制时间推进，天然有序

---

## 5. 与 StateManager 的协作

```python
class OrderProcessor:
    def __init__(self, message_bus: MessageBus, state_manager: StateManager):
        self._message_bus = message_bus
        self._state_manager = state_manager
    
    def process(self, event: OrderEvent) -> None:
        # 1. 更新 Order 状态
        order = self._cache.get_order(event.client_order_id)
        order.apply(event)
        self._cache.update_order(order)
        
        # 2. 进程内广播
        self._message_bus.publish(
            f"events.order.{order.strategy_id}", 
            event
        )
        
        # 3. 跨进程同步（StateManager 负责）
        self._state_manager.sync_order(order)
        self._state_manager.broadcast_event(event)
```

```python
class StateManager:
    def sync_order(self, order: Order):
        """同步订单状态到 Redis"""
        key = f"state:{self._exchange}:order:{order.client_order_id}"
        self._redis.hset(key, mapping=order.to_state_dict())
    
    def broadcast_event(self, event: OrderEvent):
        """广播事件到 Redis Pub/Sub（供 WebAPI 订阅）"""
        channel = f"pub:{self._exchange}:order"
        self._redis.publish(channel, event.to_json())
```

---

## 6. 初始化与注册流程

```python
# Trading Node 启动时
def init_trading_node():
    message_bus = MessageBus()
    
    # 各组件注册订阅
    signal_engine = SignalEngine(message_bus)
    message_bus.register(
        f"events.order.{strategy_id}", 
        signal_engine.on_order_event
    )
    
    portfolio = Portfolio(message_bus)
    message_bus.register(
        f"events.position.{strategy_id}",
        portfolio.on_position_event
    )
    
    protection_engine = ProtectionEngine(message_bus)
    message_bus.register(
        f"events.order.{strategy_id}",
        protection_engine.on_order_event
    )
    message_bus.register(
        f"events.position.{strategy_id}",
        protection_engine.on_position_event
    )
    
    # OrderProcessor 注册接收点
    order_processor = OrderProcessor(message_bus, state_manager, cache)
    message_bus.register(
        "OrderProcessor.process",
        order_processor.process
    )
```

---

## 7. 回测与实盘的差异

| 维度 | 回测 | 实盘 |
|------|------|------|
| MessageBus | 相同 | 相同 |
| 事件入口 | BacktestExecutor 直接调用 | WebSocket → 队列 → 单线程处理 |
| StateManager | Mock（不写 Redis） | 真实写 Redis |
| 事件顺序 | SimulatedClock 控制 | 队列 FIFO 保证 |

---

## 待完善（低优先级）

1. 通配符订阅的实现细节
2. MessageBus 生命周期管理（组件销毁时的清理）
3. 监控指标（事件延迟、handler 耗时）

---

## 评分
92/100
