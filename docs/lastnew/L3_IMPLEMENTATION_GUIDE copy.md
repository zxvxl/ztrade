# L3：实现指引

> **版本**: 2.0  
> **日期**: 2026-02-25  
> **规则依赖**: `L1_FOUNDATION.md`、`L2_MODULE_SPECS.md`  
> **定位**: 关键改动点、组件骨架、迁移方案。不含完整实现——实现交给编码阶段。

---

## 一、P0 基础设施改动

### 1.1 TradingNode — Node ID（I-01）

**文件**：`ztrade/trading_node/node.py`

改动点：
- `__init__()` 新增 `self._node_id = f"{exchange}_{mode}"`
- 保留 `self._exchange` 供 adapter 路由使用
- `_stage2_connect_redis()` 中 Cache/StateManager/CommandHandler 初始化改用 `_node_id`
- 心跳写入键改为 `state:{node_id}`

影响范围：所有读写 Redis 的组件（Cache、StateManager、CommandHandler）的 exchange 参数传入 node_id 即可，无需改内部逻辑。

### 1.2 Redis→WebSocket 桥接（I-03）

**新建文件**：`ztrade/webapi/redis_bridge.py`

骨架：

```python
async def redis_pubsub_bridge(redis_client) -> None:
    """订阅 pub:* 频道，转发到 WebSocket。在 app.py lifespan 中启动。"""
    pubsub = redis_client.pubsub()
    pubsub.psubscribe("pub:*")
    # 循环：get_message → 解析 channel(pub:{node_id}:{event_type}) → broadcast

async def _dispatch(channel: str, raw_data: str) -> None:
    """解析频道，构造 event 消息，广播。alert 类型同时写入 AlertStore。"""
    parts = channel.split(":", 2)  # ["pub", node_id, event_type]
    # 注意：node_id 可能含下划线（如 binance_live），split(":", 2) 是安全的
```

在 `app.py` lifespan 中：

```python
bridge_task = asyncio.create_task(redis_pubsub_bridge(redis))
# yield
# bridge_task.cancel()
```

### 1.3 告警发布工具函数（I-02）

**新建文件**：`ztrade/infra/alert_publisher.py`

骨架：

```python
def publish_alert(redis_client, node_id, alert_type, severity, message, context, suggested_action=""):
    """构造 L1 §7.1 格式的 alert payload，发布到 pub:{node_id}:alert。"""
```

调用方：DataEngine（data_stale）、RiskEngine（risk_trigger、node_halted）、ProtectionEngine（bracket_triggered）、连接管理（connection_lost）。

### 1.4 数据新鲜度写入（I-04）

**文件**：`ztrade/data/data_engine.py`

改动点：在 `_store_candle()` 之后，写入 `state:{node_id}:candle_ts:{symbol}:{interval}` = `str(candle.close_time_ms)`。

注意：D-04 后 Cache 的 `_exchange` 属性实际为 node_id，直接用 `self._cache._exchange` 作为 node_id。

### 1.5 操作审计（I-05）

**新建文件**：`ztrade/infra/operation_audit.py` — OperationAuditLogger 类  
**新建文件**：`ztrade/webapi/audit_middleware.py` — AuditMiddleware

骨架：

```python
class AuditMiddleware(BaseHTTPMiddleware):
    """拦截 POST/PUT/DELETE（跳过 /ws, /health, /admin），写基础审计。"""
    # handler 层通过 request.state.audit_logger 补充 before/after

class OperationAuditLogger:
    """SQLite operation_audit 表（L1 §6.2 schema），线程安全。"""
    def log(self, event_type, actor_type, node_id, operation, ...): ...
    def query(self, node_id=, actor_type=, event_type=, ...): ...
```

---

## 二、P1 底层数据补全

### 2.1 ProtectionEngine 写 Redis（I-06）

**文件**：`ztrade/risk/protection_engine.py`

改动点：
1. `__init__()` 新增 `node_id` 和 `redis_client` 参数
2. 新增 `_sync_bracket_to_redis(prot, current_price)` 方法
   - 频率控制：价格变化 >0.1% 或 5 秒
   - 写入 `state:{node_id}:bracket:{prot.position_id}`（字段见 L1 §2.1）
3. 新增 `_mark_bracket_closed(prot, trigger_type, close_reason)` 方法

**注意事项**：
- 当前 `Protection` dataclass 没有 `take_profit_status` 字段
- tp_status 需要从 `take_profit_order_id` 推断：有 order_id 且未触发 → ACTIVE，无 → NONE，触发 → TRIGGERED
- 不要把 tp_status 和 sl_status 都赋值为 `prot.stop_status.value`

### 2.2 close_reason 写入（I-07）

| 来源 | close_reason | 写入位置 |
|------|-------------|---------|
| TP 订单成交 | `"TP"` | ProtectionEngine._on_order_event() |
| SL 订单成交 | `"SL"` | ProtectionEngine._on_order_event() |
| R1 日亏损 | `"R1_halt"` | RiskEngine（HALTED 触发时） |
| R5 保证金 | `"R5_margin"` | RiskEngine（保证金不足时） |
| 手动平仓 | `"manual"` | CommandHandler._handle_close_position() |

### 2.3 daily_pnl 写入（补充 R1/R4 数据源）

**文件**：`ztrade/portfolio/portfolio.py`

改动点：`_handle_fill()` 中订单成交后，更新每日盈亏数据：

```python
def _update_daily_pnl(self, symbol: str, realized_pnl: float):
    """成交后更新两个 Redis 数据源，供风控 R1/R4 计算。"""
    node_id = self._cache._exchange  # I-01 后实为 node_id

    # 1. 品种级：state:{node_id}:daily_pnl:{symbol}（STRING，当日累计）
    key = f"state:{node_id}:daily_pnl:{symbol}"
    self._cache._redis.incrbyfloat(key, realized_pnl)
    self._cache._redis.expire(key, 86400)  # 24h TTL 自动过期

    # 2. 账户级：state:{node_id}:account 的 daily_pnl 字段（HASH field）
    acct_key = f"state:{node_id}:account"
    self._cache._redis.hincrbyfloat(acct_key, "daily_pnl", realized_pnl)
```

**每日重置**：需在 TradingNode 中注册 UTC 00:00 定时任务，清零所有 `state:{node_id}:daily_pnl:*` 和 `account.daily_pnl`。

### 2.4 CommandHandler 扩展（I-08）

**文件**：`ztrade/infra/command_handler.py`

新增命令处理：

```python
CMD_CLOSE_POSITION = "CLOSE_POSITION"
CMD_STOP_STRATEGY = "STOP_STRATEGY"
CMD_RELOAD_STRATEGY_PARAMS = "RELOAD_STRATEGY_PARAMS"

def _handle_close_position(self, payload):
    """payload: {symbol, strategy_id, reason}
    通过 ExecutionEngine 发出市价平仓单。写 close_reason="manual"。"""

def _handle_stop_strategy(self, payload):
    """payload: {strategy_id, reason}
    调用 SignalEngine.unregister_strategy()。"""

def _handle_reload_strategy_params(self, payload):
    """payload: {strategy_id}
    找到对应策略的 StrategyParamConfig，调用 reload()。"""
```

前提：CommandHandler 需持有 ExecutionEngine 和 SignalEngine 引用（由 TradingNode 初始化时注入）。

**初始化顺序要求**：TradingNode 中必须先创建 ExecutionEngine 和 SignalEngine，再创建 CommandHandler。当前 `_stage2_connect_redis()` 中 CommandHandler 初始化较早，需调整到 `_stage3_build_engines()` 之后，或在 CommandHandler 中使用延迟注入（setter）：

```python
# 方案 A：延迟注入（推荐，改动最小）
cmd_handler = CommandHandler(redis, node_id)
# ... 创建引擎 ...
cmd_handler.set_engines(execution_engine=ee, signal_engine=se)

# 方案 B：调整初始化顺序，CommandHandler 移到 _stage3 末尾
```

### 2.4 RuntimeConfig Redis Key 迁移（I-09）

**文件**：`ztrade/infra/runtime_config.py`

改动：
- `self._exchange` 改为接收 `node_id`（由 TradingNode 注入，格式 `binance_live`）
- `self._redis_key` 从 `ztrade:runtime_config:{exchange}` 改为 `config:{node_id}:risk`

迁移方案：

```python
def _migrate_redis_key(self):
    """启动时检测旧 key，迁移到新 key，删除旧 key。
    注意：旧 key 使用 exchange 名（如 binance），新 key 使用 node_id（如 binance_live）。
    """
    exchange_name = self._node_id.split("_")[0]  # binance_live → binance
    old_key = f"ztrade:runtime_config:{exchange_name}"
    new_key = self._redis_key  # config:{node_id}:risk

    if self._redis.exists(old_key):
        if not self._redis.exists(new_key):
            data = self._redis.hgetall(old_key)
            if data:
                self._redis.hset(new_key, mapping=data)
        # 无论新 key 是否已存在，都清理旧 key（避免新旧共存导致歧义）
        self._redis.delete(old_key)
        logger.info("migrated redis key %s → %s", old_key, new_key)
```

在 `__init__()` 末尾调用 `_migrate_redis_key()`。

---

## 三、P2 关键业务组件骨架

### 3.1 DecisionStore 新增方法

**文件**：`ztrade/infra/decision_store.py`

```python
def list_signal_summaries(self, node_id=, start_ms=, end_ms=, symbol=,
                          strategy_name=, direction=, decision=, source=,
                          limit=100, offset=0) -> tuple[int, list[dict]]:
    """三表 JOIN，一次返回含 decision 和 intent_status 的摘要。
    注意列名：s.trace_id, s.timestamp_ms, s.strategy_name, s.symbol,
             r.final_decision, r.triggered_rules, i.status AS intent_status"""

def get_timeline_stats(self, granularity="hour", node_id=, start_ms=, end_ms=,
                       symbol=, strategy_name=) -> list[dict]:
    """按时间桶聚合，返回 {bucket_start_ms, total, approved, denied, reduced, approval_rate}"""

def get_strategy_stats(self, node_id, strategy_name, hours=24) -> dict:
    """单策略统计。注意：过滤用 s.strategy_name（类名），不是 strategy_id。
    JOIN 用 r.trace_id = s.trace_id。决策列用 r.final_decision。"""
```

### 3.2 AlertStore

**新建文件**：`ztrade/infra/alert_store.py`

```python
class AlertStore:
    """告警历史持久化（L1 §6.3 schema），线程安全。"""
    def save(self, alert: dict) -> None: ...         # 幂等（alert_id 去重）
    def query(self, node_id=, alert_type=, severity=, status=,
              since_ms=, limit=100, offset=0) -> tuple[int, list[dict]]: ...
    def set_status(self, alert_id, status) -> bool: ...
    def summary(self) -> dict: ...                    # by_severity, by_node
```

与 redis_bridge 集成：`_dispatch()` 中 event_type=="alert" 时调用 `alert_store.save(data)`。

### 3.3 StrategyParamConfig

**新建文件**：`ztrade/infra/strategy_config.py`

```python
class StrategyParamConfig:
    """每个策略实例的运行时参数。Redis key: config:strategy:{strategy_id}"""
    def __init__(self, strategy_id, defaults, redis=None): ...
    def get(self, key, default=None): ...
    def set(self, key, value): ...      # 同步写 Redis HSET
    def reload(self): ...               # 从 Redis 重新加载
    def get_all(self) -> dict: ...
    def get_defaults(self) -> dict: ...
```

### 3.4 AIToolkit

**新建文件**：`ztrade/ai/toolkit.py`

```python
class AIToolkit:
    """AI 工具层。读工具直接返回数据，写工具创建 PendingAction。"""
    def __init__(self, redis, decision_store, node_id): ...

    # 读工具（7个）
    def get_positions(self) -> list[dict]: ...
    def get_account(self) -> dict: ...
    def get_risk_status(self) -> dict: ...
    def get_decision_stats(self, hours=24) -> dict: ...
    def get_recent_signals(self, n=20) -> list[dict]: ...
    def get_bracket_status(self, position_id) -> dict: ...
    def get_node_health(self) -> dict: ...

    # 写工具（4个，返回 PendingAction）
    def pause_strategy(self) -> PendingAction: ...
    def close_position(self, symbol) -> PendingAction: ...
    def update_risk_param(self, rule_key, value) -> PendingAction: ...
    def update_strategy_param(self, strategy_id, key, value) -> PendingAction: ...
```

### 3.5 PatrolScheduler

**新建文件**：`ztrade/ai/patrol.py`

```python
class PatrolScheduler:
    """15 分钟定时巡检。不依赖异常事件，主动拉取全局状态。"""
    def __init__(self, toolkit: AIToolkit, analyzer, actuator, interval_min=15): ...
    def start(self): ...   # 守护线程
    def stop(self): ...
    def tick(self): ...    # 调工具 → 构造 context → analyzer.patrol() → 处理 insights
```

### 3.6 AIChat

**新建文件**：`ztrade/ai/chat.py`

```python
class AIChat:
    """对话式 AI。接收自然语言 → 工具调用 → LLM 回答 → 可选建议卡片。"""
    def __init__(self, toolkit: AIToolkit, analyzer, chat_store): ...
    def handle(self, message, node_id, session_id=None) -> ChatResponse: ...
```

---

## 四、DecisionStore node_id 迁移

**文件**：`ztrade/infra/decision_store.py`

幂等迁移逻辑（在 `__init__` 中调用）：

```python
def _migrate_node_id(self):
    for table in ("signal_traces", "risk_check_traces", "order_intents"):
        cols = [row[1] for row in self._conn.execute(f"PRAGMA table_info({table})")]
        if "node_id" not in cols:
            self._conn.execute(
                f"ALTER TABLE {table} ADD COLUMN node_id TEXT NOT NULL DEFAULT 'unknown'"
            )
            self._conn.execute(
                f"CREATE INDEX IF NOT EXISTS idx_{table}_node ON {table}(node_id)"
            )
    self._conn.commit()
```

所有 `save_*` 方法新增 `node_id` 参数，调用方（TradingNode 内各引擎）传入 `self._node_id`。

**WAL 模式配置**（D-06）：DecisionStore `__init__` 中必须开启 WAL 模式，以支持 TradingNode 写入 + WebAPI 只读的跨进程并发：

```python
self._conn.execute("PRAGMA journal_mode=WAL")
self._conn.execute("PRAGMA busy_timeout=5000")  # 等待锁最多 5s
```

WebAPI 端以只读方式打开同一 SQLite 文件：

```python
conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
```

**历史数据回填**：对于单节点部署的历史记录（`node_id = 'unknown'`），可在迁移后手动回填：

```python
# 仅适用于单节点部署场景，明确知道唯一 node_id
def backfill_node_id(conn, actual_node_id: str):
    for table in ("signal_traces", "risk_check_traces", "order_intents"):
        conn.execute(
            f"UPDATE {table} SET node_id = ? WHERE node_id = 'unknown'",
            (actual_node_id,),
        )
    conn.commit()
```

多节点部署的历史数据无法自动回填，保持 `'unknown'` 即可，不影响新数据。

---

## 五、SignalEngine 策略注册表发布

**文件**：`ztrade/signal/signal_engine.py`

改动点：
1. `__init__` 中获取 `self._redis` 和 `self._node_id`（从 Cache）
2. `register_strategy()` / `unregister_strategy()` 末尾调用 `_publish_registry()`
3. `_publish_registry()` 序列化当前策略列表写入 `state:{node_id}:strategies`（STRING JSON）

注意：`is_paused` 是引擎级别状态（`self._paused`），不是每个策略独立的暂停状态。

---

## 六、Portfolio 改动

**文件**：`ztrade/portfolio/portfolio.py`

改动点：
1. `_handle_fill()` 开仓时，获取 `signal_id`（通过 DecisionStore 查 latest active OrderIntent by symbol+strategy）
2. 调用 `cache.add_position()` 时传入 `signal_id` 和 `opened_at_ms`

**降级方案**：若从 OrderFilled 事件无法直接获取 signal_id，通过 DecisionStore 按 `symbol + strategy_name + 最近时间` 查询。

---

## 七、WebAPI deps.py 扩展

**文件**：`ztrade/webapi/deps.py`

新增：

```python
def resolve_node_id(exchange: str, mode: str = "live") -> str:
    return f"{exchange}_{mode}"

def get_node_or_404(exchange: str, mode: str = "live"):
    node_id = resolve_node_id(exchange, mode)
    # 优先查 in-process registry，fallback Redis

def get_audit_logger() -> OperationAuditLogger: ...
def get_alert_store() -> AlertStore: ...
```

所有节点相关路由新增 `mode: str = Query("live")` 参数。

---

## 八、前端架构

技术栈：Vue 3（已有），ECharts（图表），WebSocket 客户端。

### 路由规划

| 路由 | 模块 | 文件 |
|------|------|------|
| `/ops-monitor` | 运维监控（默认首页） | ops-monitor.vue |
| `/decision-lab` | 决策信号实验室 | decision-lab.vue |
| `/positions` | 仓位生命周期 | position-lifecycle.vue |
| `/risk` | 风险合规大脑 | risk-brain.vue |
| `/strategy` | 策略实验室 | strategy-lab.vue |
| `/market` | 实时行情 | market-view.vue |
| `/backtest` | 回测结果 | backtest.vue |
| `/ai/history` | AI 操作历史 | ai-history.vue |

### WebSocket 客户端规范

```javascript
// 指数退避重连，最大 30s
// 断线期间降级为 HTTP 轮询（3s），顶部显示黄色 Banner
// 重连成功后恢复 WebSocket，移除 Banner
```

### 跨模块跳转实现

所有跳转通过 URL query params。每个页面 `onMounted` 时读取 URL params 自动应用过滤器。

```javascript
// 示例：从风险大脑跳到决策实验室
router.push({ path: '/decision-lab', query: { rule_id: 'R1', decision: 'DENIED', node_id } })

// 决策实验室 onMounted 读取 query
const route = useRoute()
if (route.query.rule_id) {
  filterState.decision = 'DENIED'
  filterState.triggered_rules = route.query.rule_id
}
```

### 节点选择器

全局顶栏组件，切换节点后所有页面数据刷新。live 节点显示红色标签，paper 黄色，backtest 蓝色。过滤掉 `backtest_*` 前缀的节点（回测不在运维监控展示）。

---

## 九、回测 Web 集成（I-19）

回测为独立子模块，BacktestEngine 不写 Redis，不发 pub:*，使用独立 DecisionStore 实例。

### API 契约

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/v1/backtest/run` | 提交回测任务（参数：策略、品种、时间范围、参数组） |
| GET | `/api/v1/backtest/runs` | 回测运行列表 |
| GET | `/api/v1/backtest/runs/{run_id}` | 回测结果详情（绩效指标、交易记录） |
| GET | `/api/v1/backtest/runs/{run_id}/decisions` | 回测决策链路（复用 DecisionStore 查询） |
| GET | `/api/v1/backtest/compare?run_ids=a,b` | 多次回测对比 |

**node_id 格式**：`backtest_{date}_{run_id[:4]}`（如 `backtest_20260225_a1b2`），与 live/paper 天然隔离。

**数据隔离**：回测 DecisionStore 使用独立 SQLite 文件（`data/backtest_{run_id}.db`），不污染生产 DecisionStore。WebAPI 通过 `run_id` 定位对应文件。

**前端路由**：`/backtest`，包含回测列表、结果详情、对比视图。

---

## 十、WebAPI 路由前缀迁移

当前 `app.py` 中路由挂载在根路径（如 `/config/{exchange}`），需统一迁移到 `/api/v1/` 前缀（L1 §四）。

**迁移方式**：

```python
# app.py
from fastapi import APIRouter

api_v1 = APIRouter(prefix="/api/v1")
api_v1.include_router(config_router)
api_v1.include_router(risk_router)
api_v1.include_router(node_router)
# ...
app.include_router(api_v1)
```

**兼容性**：如需兼容旧路径，可临时保留旧路由 redirect：

```python
@app.get("/config/{exchange}", deprecated=True)
async def legacy_config(exchange: str):
    return RedirectResponse(f"/api/v1/config/{exchange}")
```

v2 移除旧路由。

---

## 十一、待确认事项

在开始编码前需确认的外部依赖：

| 事项 | 影响模块 | 降级方案 |
|------|---------|---------|
| TradingNode 是否发布 `pub:{node_id}:signal` | 决策实验室、策略实验室 | 5s HTTP 轮询 |
| TradingNode 是否发布 `pub:{node_id}:position` | 仓位管理 | 2s WS snapshot |
| Portfolio 是否调用 StateManager.publish_event() | 仓位管理 | 同上 |
| account hash 是否包含 daily_pnl 字段 | 风险大脑 R1 | 需在 Portfolio 中写入 |
| CandleEvent 的时间戳字段名（close_time_ms?） | 数据新鲜度 | 需确认字段名 |
| Protection 是否有 take_profit_status 字段 | Bracket 写 Redis | 无则从 order_id 推断 |
| liquidation_price 数据可用性 | 风险大脑 R8 | 无则显示 N/A |
| DYNAMIC_CONFIG 底层何时实现 | 策略实验室写入、风险大脑配置写入 | v1 只读 |
