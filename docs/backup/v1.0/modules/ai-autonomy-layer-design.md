# Z-Trade AI 自治层设计

> **作者**：AI 集成工程师
> **日期**：2026-02-21
> **依据**：ADR-006/011/012/013/015/018、SYSTEM_ARCHITECTURE_v7、团队讨论共识
> **状态**：设计方案

---

## 一、架构总览

### 1.1 设计目标

| 目标 | 说明 |
|------|------|
| 持续观测 | 7x24 自动采集系统运行指标，构建实时健康视图 |
| 智能分析 | 基于规则 + LLM 混合决策，发现异常、优化参数、积累经验 |
| 受控执行 | 分级权限模型，AUTO/CONFIRM/SUGGEST 三级递进 |
| 完整审计 | 每次 AI 决策写入结构化审计日志，支持事后回溯 |
| 人工审核 | CONFIRM/SUGGEST 级操作必须人工明确 approve/reject |
| 多渠道通知 | Telegram Bot 推送开平仓/风险告警/AI 迭代/系统健康事件 |

### 1.2 统一组件架构（四组件 + Knowledge Base）

```
+----------------------------------------------------------------+
|                      AI Autonomy Layer                         |
|                     （独立进程：AI Agent）                       |
|                                                                |
|  +--------------+                                              |
|  | MetricsStore |  Redis TimeSeries（热数据）+ SQLite（温/冷）  |
|  | (指标存储)    |  存储实时指标 + 历史归档                      |
|  +------+-------+                                              |
|         |                                                       |
|  +------v-------+                                              |
|  | AI Observer  |  感知采集：订阅 Redis pub:* + metrics:*       |
|  | (感知采集)    |  生成 SystemSnapshot                         |
|  +------+-------+                                              |
|         |                                                       |
|  +------v-------+   +--------------+                           |
|  | AI Analyzer  | <-| Knowledge    |  历史报告 + 经验积累       |
|  | (分析决策)    |   | Base (知识库) |  SQLite 永久存储          |
|  +------+-------+   +--------------+                           |
|         |                                                       |
|  +------v-------+   +------------------+                       |
|  | AI Actuator  |-->| NotificationSvc  |  Telegram + WebSocket |
|  | (受控执行)    |   | (通知服务)        |                       |
|  +--------------+   +------------------+                       |
|                                                                |
|  +------------------------------------------------------+      |
|  |              AuditLogger (审计日志)                    |      |
|  |  横切组件：记录所有 AI 决策到 SQLite audit_log 表     |      |
|  +------------------------------------------------------+      |
+----------------------------------------------------------------+
```

### 1.3 进程模型与边界

AI Agent 是独立进程，不在 Trading Node 内运行。

```
+----------+  +----------+  +----------+
| Trading  |  | Trading  |  | Trading  |
| Node     |  | Node     |  | Node     |
| Binance  |  | OKX      |  | Bybit    |
+----+-----+  +----+-----+  +----+-----+
     |              |              |
     +--------------+--------------+
                    |
              +-----v-----+
              |   Redis   |
              +-----+-----+
                    |
        +-----------+-----------+
        |           |           |
  +-----v-----+  +--v--------+  +--v--------------+
  |  WebAPI   |  | AI Agent |  | Telegram Bot   |
  |  进程     |  | 进程      |  | (AI Agent 内)  |
  +-----------+  +----------+  +----------------+
```

**数据流边界**：

- Trading Node 进程内:
  - MessageBus -> AIMetricsInterceptor -> Redis (ai:metrics:*)
  - 各引擎 -> MetricsCollector -> Redis (ai:metrics:*)

- AI Agent 进程内:
  - AI Observer <- Redis (ai:metrics:* + pub:*)
  - AI Analyzer <- AI Observer + Knowledge Base (SQLite)
  - AI Actuator -> Redis (cmd:{exchange}) [AUTO 操作]
  - AI Actuator -> WebAPI /cmd/* [CONFIRM/SUGGEST 操作]
  - NotificationService -> Telegram Bot API
  - AuditLogger -> SQLite (audit_log)

**关键约束**：AI 下发的命令到达 Trading Node 后，走正常的 CommandHandler -> SignalDispatcher -> FilterChain -> RiskEngine 流程，不绕过任何检查。AI 在任何场景下都不能直接下单。

---

## 二、指标采集（MetricsStore + Observer）

### 2.1 双通道采集

| 通道 | 运行位置 | 采集内容 | 写入目标 |
|------|----------|----------|----------|
| AIMetricsInterceptor | Trading Node 进程 | 事件频率、延迟、错误率（从 MessageBus 被动采集） | Redis `ai:metrics:{exchange}:events` |
| MetricsCollector | Trading Node 进程 | 业务语义指标（胜率、持仓集中度、资金利用率） | Redis `ai:metrics:{exchange}:*` |
| AI Observer | AI Agent 进程 | 消费 Redis 指标 + pub:* 事件，生成 SystemSnapshot | 内存 + SQLite（归档） |

### 2.2 MetricsCollector 接口（轻量、非阻塞）

```python
class MetricsCollector:
    """轻量指标收集器 - 注入到各 Trading Node 引擎"""

    def __init__(self, redis_client: IRedisClient, exchange: str,
                 flush_size: int = 50, flush_interval_ms: int = 1000):
        self._redis = redis_client
        self._exchange = exchange
        self._buffer: list[tuple[str, float, int]] = []
        self._counters: dict[str, int] = defaultdict(int)
        self._flush_size = flush_size
        self._flush_interval_ms = flush_interval_ms

    def record(self, name: str, value: float) -> None:
        """记录数值指标（非阻塞，内部缓冲后批量写入）"""
        self._buffer.append((name, value, self._clock.timestamp_ms()))
        if len(self._buffer) >= self._flush_size:
            self._flush()

    def increment(self, name: str) -> None:
        """计数器递增"""
        self._counters[name] += 1

    def _flush(self) -> None:
        """批量写入 Redis，发布通知"""
        if not self._buffer and not self._counters:
            return
        pipe = self._redis.pipeline()
        for name, value, ts in self._buffer:
            key = f"ai:metrics:{self._exchange}:{name}"
            pipe.hset(key, mapping={"value": value, "ts": ts})
        for name, count in self._counters.items():
            key = f"ai:metrics:{self._exchange}:counters:{name}"
            pipe.incrby(key, count)
        pipe.publish(f"pub:{self._exchange}:metrics", "flush")
        pipe.execute()
        self._buffer.clear()
        self._counters.clear()
```

### 2.3 Trading Node 初始化顺序（扩展 ADR-012）

```
1. 加载配置
2. 连接 Redis
3. 连接交易所 API/WS
4. 初始化基础设施：
   -> MessageBus
   -> Cache
   -> MetricsCollector              <- 新增
   -> StateManager
5. 初始化引擎（注入 MetricsCollector）：
   -> DataEngine(message_bus, metrics_collector)
   -> Portfolio(message_bus, cache, metrics_collector)
   -> RiskEngine(message_bus, cache, metrics_collector)
   -> SignalEngine(message_bus, metrics_collector)
   -> ExecutionEngine(message_bus, metrics_collector)
   -> ProtectionEngine(message_bus, metrics_collector)
6. 注册 CommandHandler
7. 注册 MessageBus 拦截器（AIMetricsInterceptor）  <- 新增
8. 状态 -> RUNNING
```

### 2.4 Redis Key 命名空间（统一 `ai:` 前缀）

| Key 模式 | 内容 | 更新频率 |
|----------|------|----------|
| `ai:metrics:{exchange}:engines:{engine_name}` | 引擎级指标快照 | 每 10s |
| `ai:metrics:{exchange}:strategies:{strategy_id}` | 策略级指标（含信号漏斗） | 每 30s |
| `ai:metrics:{exchange}:events` | 事件维度指标（拦截器采集） | 每次 flush |
| `ai:metrics:{exchange}:counters:*` | 计数器 | 实时递增 |
| `ai:snapshot:{exchange}` | AI Observer 生成的系统快照 | 每 60s |

### 2.5 引擎级指标示例

```json
{
  "ai:metrics:binance:engines:signal_engine": {
    "total_signals": 1234,
    "signals_last_1h": 12,
    "avg_signal_latency_ms": 45,
    "last_signal_at": 1708000000,
    "active_strategies": 3,
    "strategies_in_cooldown": 1,
    "long_short_ratio_24h": 1.8,
    "filter_reject_rate_1h": 0.15,
    "risk_reject_rate_1h": 0.05
  },

  "ai:metrics:binance:engines:risk_engine": {
    "engine_status": "READY",
    "halted_since": null,
    "total_margin_usage": 0.65,
    "daily_realized_pnl_pct": -0.032,
    "rule_headroom": {
      "R1": 0.018,
      "R3_BTCUSDT": 0.12,
      "R5": 0.15,
      "R6_LONG": 0.15
    },
    "protection_stats": {
      "total_protections": 5,
      "active_stops": 4,
      "failed_stops": 0,
      "local_monitoring_active": 1
    },
    "daily_stats": {
      "signals_received": 100,
      "approved": 80,
      "rejected": 15,
      "reduced": 5,
      "rejection_by_rule": { "R1": 2, "R4": 8, "R7": 5 }
    }
  },

  "ai:metrics:binance:engines:execution_engine": {
    "avg_submit_to_fill_ms": 230,
    "p99_submit_to_fill_ms": 890,
    "avg_slippage_pct": 0.0003,
    "partial_fill_rate": 0.05,
    "rejection_rate": 0.02,
    "event_queue_depth": 3,
    "dropped_events": 0
  }
}
```

### 2.6 策略级指标（含信号漏斗）

```json
{
  "ai:metrics:binance:strategies:btc_trend_01": {
    "win_rate_24h": 0.62,
    "profit_factor_24h": 1.85,
    "sharpe_ratio_7d": 1.2,
    "max_drawdown_pct_7d": 3.5,
    "total_trades_24h": 8,
    "avg_holding_minutes": 127,

    "signals_generated_24h": 20,
    "signals_filtered_24h": 5,
    "signals_risk_rejected_24h": 2,
    "signals_executed_24h": 13,
    "signal_conversion_rate": 0.65,

    "avg_confidence_24h": 0.78,
    "profitable_signal_pct": 0.62,

    "is_running": true,
    "is_in_cooldown": false,
    "has_open_position": true,
    "position_side": "LONG",
    "position_unrealized_pnl_pct": 2.3,

    "indicators": {
      "ATR_14": 1250.5,
      "SMA_20": 42150.0,
      "SMA_50": 41800.0
    },

    "ts_updated": 1708000000
  }
}
```

### 2.7 SystemSnapshot 数据结构

```python
@dataclass
class SystemSnapshot:
    """AI Observer 生成的系统全景快照"""
    snapshot_id: str
    exchange: str
    timestamp_ms: int

    # 节点状态
    node_status: str                    # RUNNING / DEGRADED / FAILED
    node_uptime_ms: int
    last_heartbeat_ms: int

    # 引擎指标
    engines: dict[str, dict]            # engine_name -> metrics dict

    # 策略指标
    strategies: dict[str, dict]         # strategy_id -> metrics dict

    # 账户概览
    account: AccountSnapshot

    # 连接状态
    connections: dict[str, ConnectionStatus]  # ws_rest -> status

    # 最近事件摘要
    recent_alerts: list[AlertEvent]     # 最近 10 条告警
    recent_trades: list[TradeEvent]     # 最近 10 笔成交

@dataclass
class AccountSnapshot:
    total_equity: Decimal
    available_margin: Decimal
    margin_usage_pct: float
    daily_pnl_pct: float
    open_positions_count: int
    total_unrealized_pnl: Decimal

@dataclass
class ConnectionStatus:
    name: str
    connected: bool
    latency_ms: int
    last_message_at: int
    reconnect_count: int
```

---

## 三、分析决策（AI Analyzer）

### 3.1 混合决策架构

```
                    SystemSnapshot
                         |
            +------------+------------+
            v            v            v
    +----------+  +----------+  +----------+
    | 规则引擎  |  | 统计引擎  |  | LLM 引擎  |
    | (确定性)  |  | (量化)    |  | (智能)    |
    +----+-----+  +----+-----+  +----+-----+
         |              |              |
         +--------------+--------------+
                        v
                  ActionProposal
                        |
                  AuditLogger.log()
                        |
                  AI Actuator
```

### 3.2 规则引擎（确定性，高频触发）

```python
class RuleEngine:
    """基于阈值的确定性规则，不涉及 LLM"""

    def evaluate(self, snapshot: SystemSnapshot) -> list[ActionProposal]:
        proposals = []

        # 心跳超时检测
        if snapshot.seconds_since_heartbeat > 30:
            proposals.append(ActionProposal(
                action="ALERT",
                params={"severity": "CRITICAL", "message": f"Node {snapshot.exchange} heartbeat timeout"},
                permission_level=PermissionLevel.AUTO,
                trigger="rule:heartbeat_timeout"
            ))

        # 风控余量预警
        for rule, headroom in snapshot.engines.get("risk_engine", {}).get("rule_headroom", {}).items():
            if headroom < 0.05:
                proposals.append(ActionProposal(
                    action="ALERT",
                    params={"severity": "HIGH", "message": f"Risk rule {rule} headroom only {headroom:.1%}"},
                    permission_level=PermissionLevel.AUTO,
                    trigger=f"rule:risk_headroom_{rule}"
                ))

        # 策略退化检测
        for sid, metrics in snapshot.strategies.items():
            if metrics.get("win_rate_24h", 1.0) < 0.3 and metrics.get("total_trades_24h", 0) > 5:
                proposals.append(ActionProposal(
                    action="PAUSE_STRATEGY",
                    params={"strategy_id": sid, "reason": "win_rate_below_30pct"},
                    permission_level=PermissionLevel.CONFIRM,
                    trigger=f"rule:strategy_degradation:{sid}"
                ))

        return proposals
```

### 3.3 LLM 引擎（低频，深度分析）

```python
class LLMAnalyzer:
    """调用外部 LLM API 做深度分析，每 30 分钟或事件触发"""

    def __init__(self, llm_client: ILLMClient, knowledge_base: KnowledgeBase):
        self._llm = llm_client
        self._kb = knowledge_base

    async def analyze(self, snapshot: SystemSnapshot,
                      recent_reports: list[AnalysisReport]) -> AnalysisReport:
        # 构造 Prompt
        context = self._build_context(snapshot, recent_reports)
        prompt = self._build_analysis_prompt(context)

        # 调用 LLM
        response = await self._llm.chat(prompt, response_format=AnalysisReportSchema)

        # 解析结构化响应
        report = AnalysisReport.from_llm_response(response)

        # 存入知识库
        self._kb.save_report(report)

        return report

class ILLMClient(ABC):
    """LLM 客户端接口，支持 Mock 注入"""
    @abstractmethod
    async def chat(self, prompt: str, response_format: dict | None = None) -> str:
        pass
```

### 3.4 AI 告警触发条件

```yaml
ai_alerts:
  strategy_degradation:
    - condition: "ev_7d < 0"
      severity: WARNING
      message: "策略 {strategy_id} 7天期望值为负"

    - condition: "consecutive_losses > 8"
      severity: WARNING
      message: "策略 {strategy_id} 连续亏损 {n} 次"

    - condition: "signal_conversion_rate_24h < 0.3"
      severity: INFO
      message: "策略 {strategy_id} 信号转化率过低"

    - condition: "no_signal_hours > 48 AND is_running"
      severity: WARNING
      message: "策略 {strategy_id} 48小时未产生信号"

  risk_alerts:
    - condition: "rule_headroom.R1 < 0.02"
      severity: CRITICAL
      message: "日亏损限制余量仅 {headroom}，即将触发熔断"

    - condition: "failed_stops > 0"
      severity: CRITICAL
      message: "存在 {n} 个失败止损，需立即检查"

  system_alerts:
    - condition: "heartbeat_age > 30s"
      severity: CRITICAL
      message: "节点 {exchange} 心跳超时"

    - condition: "connection.reconnect_count > 5 in 10min"
      severity: HIGH
      message: "节点 {exchange} 频繁断线重连"
```

---

## 四、权限模型与人工审核（AI Actuator）

### 4.1 三级权限模型

| 级别 | 名称 | 操作范围 | 执行方式 |
|------|------|----------|----------|
| AUTO | 自动执行 | 只读观测、调整日志级别、调整监控阈值（只能提高不能降低）、数据补全触发、发送告警通知 | 直接写 Redis `cmd:{exchange}` |
| CONFIRM | 需人工确认 | 调整策略参数(A1)、调整风控阈值(A2)、启停策略、调整采样率（只能提高） | 发送审批请求，等待 approve/reject |
| SUGGEST | 仅建议 | 手动平仓、修改 API 配置、系统重启、修改止损价格、修改杠杆(R7) | 只发通知，人工自行决定是否执行 |

### 4.2 完整权限映射（PERMISSION_MAP）

```python
PERMISSION_MAP: dict[str, PermissionLevel] = {
    # AUTO - 自动执行
    "ALERT": PermissionLevel.AUTO,
    "SET_LOG_LEVEL": PermissionLevel.AUTO,
    "INCREASE_SAMPLING_RATE": PermissionLevel.AUTO,
    "TRIGGER_DATA_BACKFILL": PermissionLevel.AUTO,

    # CONFIRM - 需人工确认
    "ADJUST_STRATEGY_PARAM": PermissionLevel.CONFIRM,
    "ADJUST_RISK_THRESHOLD": PermissionLevel.CONFIRM,
    "PAUSE_STRATEGY": PermissionLevel.CONFIRM,
    "RESUME_STRATEGY": PermissionLevel.CONFIRM,
    "SET_TRADING_PAIR_ENABLED": PermissionLevel.CONFIRM,

    # SUGGEST - 仅建议
    "CLOSE_POSITION": PermissionLevel.SUGGEST,
    "MODIFY_STOP_LOSS": PermissionLevel.SUGGEST,
    "MODIFY_LEVERAGE": PermissionLevel.SUGGEST,
    "SYSTEM_RESTART": PermissionLevel.SUGGEST,
    "MODIFY_API_CONFIG": PermissionLevel.SUGGEST,
}
```

### 4.3 风控参数调整的特殊规则

| 参数 | 收紧方向 | 放松方向 | 硬底线 |
|------|----------|----------|--------|
| R1 日最大亏损 | AUTO（更安全）| CONFIRM | [2%, 10%] |
| R2 单笔风险 | AUTO | CONFIRM | [0.5%, 3%] |
| R3 单品种仓位 | AUTO | CONFIRM | [10%, 40%] |
| R5 总保证金 | AUTO | CONFIRM | [50%, 90%] |
| R7 最大杠杆 | -- | 不可调 | 硬底线 |
| 最小有效值 | -- | 不可调 | 硬底线 |

**二次校验规则**（由 AI Actuator 在执行前检查）：

```python
def validate_param_change(param: str, old_value: float, new_value: float) -> bool:
    # 1. 范围检查
    if new_value not in AI_TUNABLE_RANGES[param]:
        return False

    # 2. 单次幅度检查：不超过当前值 30%
    change_pct = abs(new_value - old_value) / old_value
    if change_pct > 0.30:
        return False

    # 3. 频率检查：同一参数 1 小时内最多调整 2 次
    if recent_changes_count(param, hours=1) >= 2:
        return False

    return True
```

### 4.4 ActionProposal 数据结构

```python
@dataclass
class ActionProposal:
    proposal_id: str                    # UUID
    action: str                         # 操作类型，对应 PERMISSION_MAP
    params: dict                        # 操作参数
    permission_level: PermissionLevel   # AUTO / CONFIRM / SUGGEST
    trigger: str                        # 触发来源（rule:xxx / llm:xxx）
    reasoning: str                      # AI 推理说明
    confidence: float                   # 置信度 [0, 1]
    timestamp_ms: int
    exchange: str | None                # 目标交易所（全局操作为 None）

@dataclass
class ActuatorResult:
    proposal_id: str
    status: ActuatorStatus              # EXECUTED / PENDING_APPROVAL / SUGGESTED / REJECTED / FORBIDDEN / TIMEOUT
    message: str
    executed_at: int | None
    approved_by: str | None             # 审批人（CONFIRM 级别）
    audit_log_id: str                   # 对应审计日志 ID
```

**ActuatorResult.status 枚举**：

| Status | 含义 |
|--------|------|
| EXECUTED | AUTO 级别操作已自动执行 |
| PENDING_APPROVAL | CONFIRM 级别操作等待人工审批 |
| APPROVED | CONFIRM 级别操作已被人工批准并执行 |
| REJECTED | 人工拒绝或校验未通过 |
| SUGGESTED | SUGGEST 级别操作已通知，等待人工自行决定 |
| FORBIDDEN | 操作被硬性禁止（如 AI 尝试直接下单） |
| TIMEOUT | 审批超时（默认 30 分钟），视为拒绝 |

### 4.5 人工审核机制

```
CONFIRM 级别操作流程：

  AI Actuator                     Redis                      WebAPI/Telegram
       |                            |                            |
       |  1. 创建审批请求             |                            |
       +--------------------------> |                            |
       |   HSET ai:approvals:{id}   |                            |
       |   {proposal, status:PENDING}|                           |
       |                            |                            |
       |  2. 发送通知                 |                            |
       +------------------------------------------------------> |
       |   Telegram: 审批请求消息                                  |
       |   WebSocket: 推送到前端                                   |
       |                            |                            |
       |                            |  3. 人工操作                 |
       |                            | <-------------------------- |
       |                            |   /approve_{id}            |
       |                            |   或 /reject_{id}          |
       |                            |                            |
       |  4. 读取审批结果             |                            |
       | <--------------------------  |                            |
       |   status: APPROVED/REJECTED|                            |
       |                            |                            |
       |  5. 执行（如已批准）         |                            |
       +--------------------------> |                            |
       |   写入 cmd:{exchange}       |                            |
       |                            |                            |
       |  6. 记录审计日志             |                            |
       +------> AuditLogger                                      |
```

**审批超时**：超过 30 分钟未响应，自动标记为 TIMEOUT -> REJECTED。这是不可更改的安全原则。

**Rate Limiting**：
- `max_actions_per_minute`: 10（所有级别合计）
- `max_confirm_per_hour`: 5（CONFIRM 级别单独限制）

### 4.6 审批请求 Redis 存储

```json
{
  "ai:approvals:abc-123": {
    "proposal_id": "abc-123",
    "action": "PAUSE_STRATEGY",
    "params": {"strategy_id": "btc_trend_01", "reason": "win_rate_below_30pct"},
    "permission_level": "CONFIRM",
    "reasoning": "策略 btc_trend_01 最近24小时胜率仅28%，低于30%阈值",
    "confidence": 0.85,
    "status": "PENDING",
    "created_at": 1708000000,
    "expires_at": 1708001800,
    "approved_by": null,
    "resolved_at": null
  }
}
```

---

## 五、AI 决策审计日志

### 5.1 设计原则

- **完整性**：AI 做出的任何决策（分析、建议、执行、拒绝）都必须记录
- **结构化**：JSON 格式，支持程序化查询
- **不可篡改**：写入 SQLite，使用递增 ID + 时间戳
- **可回溯**：支持按时间/类型/操作/结果筛选

### 5.2 审计日志 SQLite Schema

```sql
CREATE TABLE audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    log_id TEXT NOT NULL UNIQUE,           -- UUID
    timestamp_ms INTEGER NOT NULL,
    exchange TEXT,                          -- 目标交易所
    decision_type TEXT NOT NULL,            -- ANALYSIS / PROPOSAL / EXECUTION / REJECTION / ALERT / APPROVAL
    action TEXT,                            -- 操作类型（来自 PERMISSION_MAP）
    permission_level TEXT,                  -- AUTO / CONFIRM / SUGGEST
    trigger_source TEXT,                    -- rule:xxx / llm:xxx / schedule:xxx

    -- 输入上下文
    snapshot_summary TEXT,                 -- SystemSnapshot 关键字段摘要 (JSON)

    -- AI 推理
    reasoning TEXT,                        -- AI 分析/推理说明
    confidence REAL,                       -- 置信度

    -- 操作详情
    proposal_params TEXT,                  -- ActionProposal.params (JSON)

    -- 执行结果
    result_status TEXT,                    -- ActuatorResult.status
    result_message TEXT,

    -- 审批信息
    approval_requested_at INTEGER,
    approved_by TEXT,                      -- 审批人 (Telegram user / WebUI user)
    approved_at INTEGER,

    -- 索引字段
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE INDEX idx_audit_timestamp ON audit_log(timestamp_ms);
CREATE INDEX idx_audit_type ON audit_log(decision_type);
CREATE INDEX idx_audit_action ON audit_log(action);
CREATE INDEX idx_audit_exchange ON audit_log(exchange);
```

### 5.3 AuditLogger 接口

```python
class AuditLogger:
    """横切审计日志组件 - AI Agent 内所有决策都通过此记录"""

    def __init__(self, db_path: str):
        self._db = sqlite3.connect(db_path)
        self._ensure_schema()

    def log_analysis(self, snapshot: SystemSnapshot, report: AnalysisReport) -> str:
        """记录 AI 分析报告"""
        return self._insert(
            decision_type="ANALYSIS",
            trigger_source=report.trigger,
            snapshot_summary=self._summarize_snapshot(snapshot),
            reasoning=report.summary,
            confidence=report.confidence,
        )

    def log_proposal(self, proposal: ActionProposal) -> str:
        """记录 AI 提出的操作建议"""
        return self._insert(
            decision_type="PROPOSAL",
            action=proposal.action,
            permission_level=proposal.permission_level.value,
            trigger_source=proposal.trigger,
            reasoning=proposal.reasoning,
            confidence=proposal.confidence,
            proposal_params=json.dumps(proposal.params),
            exchange=proposal.exchange,
        )

    def log_execution(self, proposal: ActionProposal, result: ActuatorResult) -> str:
        """记录操作执行结果"""
        return self._insert(
            decision_type="EXECUTION",
            action=proposal.action,
            permission_level=proposal.permission_level.value,
            trigger_source=proposal.trigger,
            reasoning=proposal.reasoning,
            proposal_params=json.dumps(proposal.params),
            result_status=result.status.value,
            result_message=result.message,
            approved_by=result.approved_by,
            exchange=proposal.exchange,
        )

    def log_rejection(self, proposal: ActionProposal, reason: str) -> str:
        """记录被拒绝/禁止的操作"""
        return self._insert(
            decision_type="REJECTION",
            action=proposal.action,
            permission_level=proposal.permission_level.value,
            trigger_source=proposal.trigger,
            reasoning=proposal.reasoning,
            result_status="REJECTED",
            result_message=reason,
            exchange=proposal.exchange,
        )

    def log_alert(self, alert: AlertEvent) -> str:
        """记录发出的告警"""
        return self._insert(
            decision_type="ALERT",
            action="ALERT",
            permission_level="AUTO",
            trigger_source=alert.trigger,
            reasoning=alert.message,
            result_status="EXECUTED",
            exchange=alert.exchange,
        )

    def query(self, filters: AuditQueryFilters) -> list[AuditLogEntry]:
        """查询审计日志"""
        # 支持按 time_range, decision_type, action, exchange, result_status 筛选
        ...
```

### 5.4 审计日志示例

**AI 参数优化决策日志**：

```json
{
  "log_id": "audit-001",
  "timestamp_ms": 1708000000,
  "exchange": "binance",
  "decision_type": "EXECUTION",
  "action": "ADJUST_STRATEGY_PARAM",
  "permission_level": "CONFIRM",
  "trigger_source": "llm:parameter_optimization",

  "snapshot_summary": {
    "node_status": "RUNNING",
    "strategy_btc_trend_01": {
      "win_rate_24h": 0.45,
      "sharpe_7d": 0.8,
      "signal_conversion_rate": 0.65
    }
  },

  "reasoning": "策略 btc_trend_01 近7天 Sharpe 从 1.5 降至 0.8，回测验证 fast_ma=8 可将 Sharpe 提升至 1.8（OOS ratio 0.8，通过验证）",
  "confidence": 0.82,

  "proposal_params": {
    "strategy_id": "btc_trend_01",
    "parameter_name": "fast_ma",
    "current_value": 10,
    "suggested_value": 8,
    "validation": {
      "in_sample_sharpe": 1.8,
      "out_of_sample_sharpe": 1.44,
      "oos_ratio": 0.8,
      "neighbor_stability": 0.85,
      "trade_count": 45,
      "passed": true
    }
  },

  "result_status": "APPROVED",
  "result_message": "Parameter updated successfully",
  "approved_by": "telegram:user_123",
  "approved_at": 1708000120
}
```

---

## 六、Telegram Bot 集成

### 6.1 架构位置

Telegram Bot 运行在 **AI Agent 进程内部**（作为 NotificationService 的实现），不是独立进程。理由：
- Bot 是 AI 层的通知出口，与 AI Actuator 紧密耦合
- 审批回调需要直接路由到 AI Actuator
- 减少进程数量，降低运维复杂度

```
AI Agent 进程内部:
  +-------------------------------------------------+
  |                                                  |
  |  AI Actuator ---> NotificationService             |
  |                       |                          |
  |           +-----------+-----------+              |
  |           v           v           v              |
  |  TelegramNotifier  WebSocketPush  NullNotifier   |
  |       |                               (回测用)   |
  |       v                                          |
  |  TelegramBotClient                               |
  |    +-- send_message()     -> Telegram Bot API     |
  |    +-- poll_updates()     <- 接收 /approve /reject|
  |                                                  |
  +-------------------------------------------------+
```

### 6.2 NotificationService 统一接口

```python
class NotificationLevel(Enum):
    CRITICAL = "critical"    # 立即通知（Telegram + WebSocket + 声音）
    HIGH = "high"            # 高优通知（Telegram + WebSocket）
    NORMAL = "normal"        # 普通通知（WebSocket，Telegram 可选）
    LOW = "low"              # 低优通知（仅 WebSocket）

@dataclass
class Notification:
    notification_id: str
    level: NotificationLevel
    category: str            # position / risk / ai_iteration / system_health
    title: str
    body: str
    exchange: str | None
    metadata: dict           # 自定义数据
    timestamp_ms: int

@dataclass
class ApprovalRequest:
    request_id: str          # = ActionProposal.proposal_id
    action: str
    description: str
    reasoning: str
    confidence: float
    exchange: str | None
    expires_at: int          # 审批超时时间戳

@dataclass
class ApprovalResult:
    request_id: str
    approved: bool
    approved_by: str         # "telegram:{user_id}" 或 "webui:{user_id}"
    comment: str | None
    timestamp_ms: int

class INotificationService(ABC):
    @abstractmethod
    async def send(self, notification: Notification) -> None:
        """发送单向通知"""
        pass

    @abstractmethod
    async def send_approval_request(self, request: ApprovalRequest) -> None:
        """发送审批请求（异步，结果通过回调返回）"""
        pass

    @abstractmethod
    def on_approval_result(self, callback: Callable[[ApprovalResult], None]) -> None:
        """注册审批结果回调"""
        pass
```

### 6.3 Telegram Bot 实现

```python
class TelegramNotifier(INotificationService):
    """Telegram Bot 通知实现 - 使用 Long Polling 模式"""

    def __init__(self, bot_token: str, chat_id: str,
                 approval_timeout_s: int = 1800):
        self._bot_token = bot_token
        self._chat_id = chat_id
        self._approval_timeout_s = approval_timeout_s
        self._approval_callbacks: list[Callable] = []
        self._pending_approvals: dict[str, ApprovalRequest] = {}

    async def send(self, notification: Notification) -> None:
        """格式化并发送 Telegram 消息"""
        text = self._format_notification(notification)
        await self._send_message(text, parse_mode="HTML")

    async def send_approval_request(self, request: ApprovalRequest) -> None:
        """发送带 inline keyboard 的审批消息"""
        self._pending_approvals[request.request_id] = request
        text = self._format_approval_request(request)
        keyboard = {
            "inline_keyboard": [[
                {"text": "Approve", "callback_data": f"approve_{request.request_id}"},
                {"text": "Reject", "callback_data": f"reject_{request.request_id}"}
            ]]
        }
        await self._send_message(text, parse_mode="HTML", reply_markup=keyboard)

    async def _poll_loop(self) -> None:
        """Long Polling 循环，接收 Telegram callback_query"""
        offset = 0
        while self._running:
            updates = await self._get_updates(offset=offset, timeout=30)
            for update in updates:
                offset = update["update_id"] + 1
                if "callback_query" in update:
                    await self._handle_callback(update["callback_query"])

    async def _handle_callback(self, callback: dict) -> None:
        """处理审批回调"""
        data = callback["data"]  # "approve_abc-123" 或 "reject_abc-123"
        action, request_id = data.split("_", 1)
        user = callback["from"]

        if request_id not in self._pending_approvals:
            await self._answer_callback(callback["id"], "Request expired or not found")
            return

        result = ApprovalResult(
            request_id=request_id,
            approved=(action == "approve"),
            approved_by=f"telegram:{user['id']}",
            comment=None,
            timestamp_ms=int(time.time() * 1000),
        )

        del self._pending_approvals[request_id]
        for cb in self._approval_callbacks:
            cb(result)

        status_text = "Approved" if result.approved else "Rejected"
        await self._answer_callback(callback["id"], f"{status_text} successfully")
```

### 6.4 NullNotifier（回测 / 测试用）

```python
class NullNotifier(INotificationService):
    """回测和测试环境：不发送任何通知"""

    async def send(self, notification: Notification) -> None:
        pass

    async def send_approval_request(self, request: ApprovalRequest) -> None:
        pass

    def on_approval_result(self, callback: Callable) -> None:
        pass
```

在 TradingContext 中按运行模式注入：
- Live / Paper -> `TelegramNotifier`
- Backtest -> `NullNotifier`

### 6.5 通知事件清单

| 类别 | 触发源 | 通知级别 | 消息内容 |
|------|--------|----------|----------|
| **开仓** | `pub:{exchange}:order` (PositionOpened) | NORMAL | 品种/方向/价格/数量/策略名 |
| **平仓** | `pub:{exchange}:order` (PositionClosed) | NORMAL (盈利) / HIGH (亏损超阈值) | 品种/方向/盈亏金额/盈亏百分比/持仓时长 |
| **风控拒绝** | `pub:{exchange}:alert` (RiskDecisionEvent REJECTED) | HIGH | 被拒原因/触发规则/信号详情 |
| **风控缩减** | `pub:{exchange}:alert` (RiskDecisionEvent REDUCED) | NORMAL | 原始数量/缩减后数量/触发规则 |
| **日亏损熔断** | RiskEngine HALTED | CRITICAL | 当日亏损百分比/触发时间/受影响策略 |
| **止损触发** | ProtectionEngine StopTriggered | HIGH | 品种/止损价格/亏损金额 |
| **止损失败** | ProtectionEngine StopFailed | CRITICAL | 品种/失败原因/当前价格/重试状态 |
| **未保护持仓** | ProtectionEngine UnprotectedPosition | CRITICAL | 品种/数量/无保护持续时间 |
| **AI 参数建议** | AI Analyzer | NORMAL | 策略/参数/当前值/建议值/回测验证结果 |
| **AI 审批请求** | AI Actuator (CONFIRM) | HIGH | 操作类型/理由/置信度 + approve/reject 按钮 |
| **AI 操作执行** | AI Actuator (AUTO 执行后) | NORMAL | 操作类型/执行结果 |
| **AI 异常发现** | AI Analyzer | HIGH | 异常类型/影响范围/建议操作 |
| **节点状态变化** | `state:{exchange}:status` | CRITICAL (FAILED) / HIGH (DEGRADED) | 旧状态/新状态/原因 |
| **连接断开** | ConnectionManager | HIGH | 交易所/连接类型/断开时间 |
| **连接恢复** | ConnectionManager | NORMAL | 交易所/连接类型/断开时长 |
| **回撤预警** | AI RuleEngine | CRITICAL | 当前回撤百分比/阈值/建议操作 |

### 6.6 消息格式规范

所有 Telegram 消息使用 HTML 格式，包含统一头部：

```
[CRITICAL] 风控规则触发
[NORMAL] 开仓通知
```

**开仓消息模板**：
```html
<b>[OPEN] 开仓通知</b>
━━━━━━━━━━━━━━━
交易所: Binance
品种: BTCUSDT
方向: LONG
价格: $42,150.50
数量: 0.01 BTC
策略: btc_trend_01
止损: $41,500.00 (-1.54%)
━━━━━━━━━━━━━━━
<i>2026-02-21 10:30:00 UTC</i>
```

**平仓消息模板**：
```html
<b>[CLOSE] 平仓通知</b>
━━━━━━━━━━━━━━━
交易所: Binance
品种: BTCUSDT
方向: LONG -> CLOSE
入场: $42,150.50
出场: $42,520.00
盈亏: +$3.70 (+0.88%)
持仓时长: 12h 15m
策略: btc_trend_01
━━━━━━━━━━━━━━━
<i>2026-02-21 22:45:00 UTC</i>
```

**风险告警消息模板**：
```html
<b>[CRITICAL] 日亏损熔断</b>
━━━━━━━━━━━━━━━
交易所: Binance
当日亏损: -5.2%
触发规则: R1 (阈值: 5.0%)
状态: RiskEngine HALTED
受影响策略: btc_trend_01, eth_grid_01
━━━━━━━━━━━━━━━
所有开仓信号已暂停，需人工解除
<i>2026-02-21 15:30:00 UTC</i>
```

**AI 审批请求消息模板**：
```html
<b>[APPROVAL] AI 操作审批</b>
━━━━━━━━━━━━━━━
操作: 暂停策略 btc_trend_01
理由: 最近24小时胜率28%，低于30%阈值
置信度: 85%
超时: 30分钟后自动拒绝
━━━━━━━━━━━━━━━
[Approve] [Reject]
```

### 6.7 Telegram Bot 配置

```yaml
# config/notification.yaml (Layer 2)
telegram:
  enabled: true
  bot_token_env: "TELEGRAM_BOT_TOKEN"    # 从 .env 读取
  chat_id_env: "TELEGRAM_CHAT_ID"        # 从 .env 读取
  polling_timeout_s: 30
  approval_timeout_s: 1800               # 30 分钟
  rate_limit:
    max_messages_per_minute: 20          # 防止消息洪泛
    batch_delay_ms: 500                  # 批量消息间隔

  # 通知级别过滤
  min_level: "NORMAL"                    # CRITICAL / HIGH / NORMAL / LOW

  # 静默时段（可选）
  quiet_hours:
    enabled: false
    start: "23:00"
    end: "07:00"
    timezone: "Asia/Shanghai"
    override_for: ["CRITICAL"]           # CRITICAL 级别不受静默限制
```

---

## 七、Knowledge Base（知识库）

### 7.1 SQLite Schema

```sql
-- AI 分析报告
CREATE TABLE analysis_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id TEXT NOT NULL UNIQUE,
    exchange TEXT NOT NULL,
    timestamp_ms INTEGER NOT NULL,
    trigger TEXT NOT NULL,               -- schedule / event / manual
    summary TEXT NOT NULL,
    findings TEXT NOT NULL,              -- JSON array of findings
    recommendations TEXT NOT NULL,       -- JSON array of recommendations
    confidence REAL,
    snapshot_hash TEXT,                  -- 关联的 SystemSnapshot hash
    created_at TEXT DEFAULT (datetime('now'))
);

-- 经验条目（AI 从历史中学习的模式）
CREATE TABLE knowledge_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_id TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL,             -- pattern / lesson / anomaly
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    conditions TEXT NOT NULL,           -- JSON: 触发条件
    outcome TEXT NOT NULL,              -- JSON: 结果/效果
    confidence REAL,
    used_count INTEGER DEFAULT 0,
    last_used_at INTEGER,
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now'))
);

-- 策略表现历史（每日快照）
CREATE TABLE strategy_daily_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_id TEXT NOT NULL,
    exchange TEXT NOT NULL,
    date TEXT NOT NULL,                 -- YYYY-MM-DD
    metrics TEXT NOT NULL,              -- JSON: win_rate, sharpe, pnl, etc.
    market_regime TEXT,                 -- trend_up / trend_down / range / high_vol
    created_at TEXT DEFAULT (datetime('now')),
    UNIQUE(strategy_id, exchange, date)
);
```

---

## 八、数据存储分工

| 存储 | 数据类型 | 保留策略 | 查询模式 |
|------|----------|----------|----------|
| **Redis Hash + JSON** | 实时指标快照 | 自动过期（TTL 24h-7d） | 最近 N 分钟均值、实时聚合、告警阈值判断 |
| **SQLite** | AI 分析报告、审计日志、知识库条目、策略每日统计 | 永久保留 | 历史趋势分析、报告检索、经验匹配、审计查询 |

使用 Redis Hash + JSON 而非 Redis TimeSeries，理由：
- 当前系统规模下 Hash + JSON 足够高效
- 对 LLM 友好（直接读取 JSON）
- 部署简单（不需要 Redis 模块加载）
- 未来可扩展到 Redis TimeSeries 或 Prometheus（P3 优先级）

---

## 九、AI Agent 进程生命周期

### 9.1 启动依赖链

```
Redis -> Trading Node(s) -> WebAPI -> AI Agent
```

### 9.2 启动流程

| 步骤 | 内容 | 失败处理 |
|------|------|----------|
| 1 | 加载配置 | exit(2)，不重启 |
| 2 | 连接 Redis | 重试 3 次 -> exit(1) |
| 3 | 检查 Trading Node 心跳（`state:{exchange}:heartbeat`） | 超时 30s -> exit(1) |
| 4 | 检查 WebAPI 健康（`GET /api/health`） | 超时 10s -> exit(1) |
| 5 | 初始化 AI 组件 | exit(1) |
| 6 | 初始化 Telegram Bot（如已配置） | 降级运行（无 Telegram 通知） |
| 7 | 状态 -> RUNNING | - |

步骤 5 组件初始化顺序：
```
MetricsStore（连接 Redis）
-> AI Observer（订阅 Redis pub:* + ai:metrics:*）
-> Knowledge Base（打开 SQLite）
-> AuditLogger（打开 SQLite）
-> NotificationService（Telegram / Null）
-> AI Analyzer
-> AI Actuator
```

### 9.3 停止与容错

- AI Agent 停止不影响交易系统运行
- Trading Node 和 WebAPI 不依赖 AI Agent
- AI 故障时交易照常进行，只是失去 AI 观测和建议能力
- AI Agent 遵循 ADR-012 退出码约定（0=正常, 1=可重试, 2=配置错误）

---

## 十、Redis Pub/Sub 频道扩展

### 10.1 现有频道（AI Observer 订阅）

| 频道 | 内容 | AI 用途 |
|------|------|---------|
| `pub:{exchange}:order` | 订单事件 | 开平仓通知 |
| `pub:{exchange}:trade` | 成交事件 | 执行质量分析 |
| `pub:{exchange}:alert` | 告警事件 | 风控告警转发 |
| `pub:{exchange}:signal` | 信号事件 | 信号质量分析 |

### 10.2 新增频道

| 频道 | 内容 | 发布者 | 消费者 |
|------|------|--------|--------|
| `pub:{exchange}:metrics` | 指标 flush 通知 | MetricsCollector | AI Observer |
| `pub:global:ai` | AI 层自身事件（报告生成、操作执行、审批请求） | AI Actuator | WebAPI |

`pub:{exchange}:metrics` 的作用：MetricsCollector 每次批量 flush 后发布通知，AI Observer 收到后去 Redis 读取最新指标，避免轮询开销。

---

## 十一、安全边界（不可突破的红线）

| 规则 | 说明 |
|------|------|
| AI 绝不能直接下单 | 任何场景下，包括紧急情况。紧急平仓由 ProtectionEngine 兜底 |
| AI 不能降低监控采样率 | 只能提高，不能降低（降低等于降低可观测性） |
| 审批超时默认拒绝 | 30 分钟无响应 = REJECTED，不可配置为默认通过 |
| 硬底线参数不可调 | R7（最大杠杆）、最小有效值，即使人工确认也不能突破 |
| AI 操作不绕过风控 | 所有 AI 命令到 Trading Node 后走正常风控流程 |
| AI 不能访问 API Key | 安全敏感配置完全隔离 |
| AI 不能切换 Live/Paper 模式 | 运行模式是 A3 只读，AI 无权限 |

---

## 十二、配置汇总

### 12.1 .env（Layer 1）

```env
TELEGRAM_BOT_TOKEN=xxxx
TELEGRAM_CHAT_ID=xxxx
LLM_API_KEY=xxxx
LLM_API_BASE_URL=https://api.openai.com/v1
AI_SQLITE_DB_PATH=./data/ai_agent.db
```

### 12.2 config/ai-agent.yaml（Layer 2）

```yaml
ai_agent:
  # 分析频率
  rule_engine_interval_s: 10        # 规则引擎执行间隔
  llm_analysis_interval_s: 1800     # LLM 分析间隔（30 分钟）

  # 权限
  permission_model:
    approval_timeout_s: 1800
    max_actions_per_minute: 10
    max_confirm_per_hour: 5

  # LLM
  llm:
    model: "gpt-4o"
    temperature: 0.1
    max_tokens: 4096
    timeout_s: 30

  # Observer
  observer:
    snapshot_interval_s: 60
    subscribed_exchanges: ["binance", "okx"]

  # Metrics
  metrics_collector:
    flush_size: 50
    flush_interval_ms: 1000
```

### 12.3 策略参数 AI 权限标注

```yaml
# config/strategies/btc_trend.yaml（扩展）
parameters:
  fast_ma:
    value: 10
    type: int
    range: [3, 50]
    ai_permission: "auto"           # A1: AI 可自动调整
  slow_ma:
    value: 30
    type: int
    range: [10, 200]
    ai_permission: "auto"
  risk_per_trade_pct:
    value: 0.02
    type: float
    range: [0.005, 0.03]
    ai_permission: "suggest"        # A2: AI 只能建议
  trading_enabled:
    value: true
    type: bool
    ai_permission: "readonly"       # A3: AI 只读
```

---

## 十三、与其他模块的接口约定

### 13.1 回测框架集成

AI Agent 调用回测框架做参数优化时的标准流程：

```
1. AI 读取当前参数 (config/strategies/xxx.yaml)
2. AI 生成 N 组候选参数
3. 调用 BacktestEngine(config).run() 批量回测
4. 解析 result.metrics，选出最优组
5. 按 ai_permission 等级决定：auto 应用(A1) 或提交人工审批(A2)
6. 应用后持续监控实盘偏差
```

AI 参数建议必须附带验证结果：

```python
@dataclass
class AIParamSuggestion:
    suggestion_id: str
    strategy_id: str
    parameter_name: str
    current_value: Any
    suggested_value: Any
    reasoning: str
    confidence: float

    # 验证结果（必须填写，否则建议无效）
    validation: ParamValidation

@dataclass
class ParamValidation:
    in_sample_sharpe: float
    out_of_sample_sharpe: float
    oos_ratio: float                # >= 0.7 才算通过
    neighbor_stability: float       # 邻近参数表现一致性
    trade_count: int                # >= 30 才有统计意义
    market_regimes_tested: list[str]
    passed: bool
```

### 13.2 回测-实盘偏差监控

| 维度 | WARNING 阈值 | CRITICAL 阈值 | AI 动作 |
|------|-------------|--------------|---------|
| 信号方向一致率 | <99.5% | - | 排查代码路径差异 |
| 胜率偏差 | >10 百分点 | >15 百分点 | WARNING -> CRITICAL 建议暂停 |
| 累计 PnL 偏差 | >5%/月 | >10%/月 | 检查 FillModel 参数 |
| MaxDrawdown 偏差 | >2% | - | 建议审查策略 |
| 滑点均值偏差 | >0.05% (BTC) | - | 建议调整 FillModel |
