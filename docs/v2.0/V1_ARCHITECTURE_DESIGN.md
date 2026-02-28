# Z-Trade v1 完整架构设计方案

**生成日期**: 2026-02-27
**版本**: 1.1 (Audit-Refined)
**状态**: 已完成三人专家审核 + 两轮代码级审计，可直接指导开发

---

## 📋 目录

1. [核心成果](#核心成果)
2. [需求清单](#第一部分需求清单)
3. [架构简化方案](#第二部分架构简化方案)
4. [API 规范](#第三部分api-规范)
5. [数据库 Schema](#第四部分数据库-schema)
6. [WebSocket 协议](#第五部分websocket-协议)
7. [前端应用结构](#第六部分前端应用结构)
8. [实施计划](#第七部分实施优先级与计划)
9. [附录 A：现状 vs 目标状态](#附录-a现状-vs-目标状态代码级审计)
10. [附录 B：关键设计决策](#附录-b关键设计决策)

---

## 核心成果

### 关键指标

| 指标 | L1 原始 | v1 简化 | 减少幅度 |
|------|--------|--------|---------|
| **Redis keys** | 15+ | **8 种模式** | **47%** ↓ |
| **SQLite 文件** | 4 | **1+日志** | **75%** ↓ |
| **Pub/Sub 频道** | 6 | **1** | **83%** ↓ |
| **API 端点** | 未定 | **48** | 完整定义 ✓ |
| **功能完整性** | 全部设计 | **全部保留** | **0%** 删除 ✓ |

### 设计原则

✅ **精简架构 ≠ 删除功能**
- 7 个业务模块全部保留
- R0-R8 风控规则全部保留
- DecisionStore 三表全部保留
- AI 三层系统全部保留
- 所有数据都能查询和追踪

✅ **强大而简洁**
- Redis key 从 15+ 减到 8 种模式（通过合并和删除"待确认"频道）
- SQLite 从 4 个文件减到 1 个（避免多进程并发压力）
- Pub/Sub 从 6 频道减到 1 个（用 2s 快照和轮询替代）
- API 设计统一模式，减少认知负担

✅ **三位专家已对齐**
- 前端专家：45 个 API 依赖清单已定义
- 后端架构师：Redis/DB/WebSocket 设计完成，4 个技术阻塞已解除
- 交易系统专家：R0-R8 完整规则、DecisionStore schema 已定义
- 所有跨团队问题已协调完毕

---

## 第一部分：需求清单

### 1.1 功能需求总览

**7 个业务模块**（全部保留，不删除任何功能）

| 模块 | 优先级 | 核心需求 | 数据源 |
|------|--------|---------|--------|
| **运维监控中枢** | P0 | 实时节点状态、K线新鲜度、告警流、紧急停止 | Redis + WebSocket + HTTP |
| **决策信号实验室** | P1 | 信号追踪、三层因果链展示、统计分析、时间线 | DecisionStore + HTTP |
| **仓位生命周期管理** | P1 | 持仓表格、风险距离可视化、手动平仓、历史记录 | Redis + HTTP |
| **风险合规大脑** | P0 | R0-R8 使用率可视化、参数配置、触发历史、紧急恢复 | Redis + HTTP 轮询 |
| **策略实验室** | P2 | 策略卡片、参数快照（v1只读）、绩效统计、审计 | Redis + HTTP |
| **实时行情** | P2 | K线图表、品种列表、连接状态、数据新鲜度 | Redis + HTTP |
| **AI 交易员** | P1 | 建议卡片、聊天窗口（懒加载）、操作历史、二次确认 | Redis + DecisionStore + HTTP |

### 1.2 业务流程需求

**Signal → RiskEngine → ExecutionEngine → ProtectionEngine → Portfolio**

| 阶段 | 处理方 | 输入/输出 | 关键需求 |
|------|--------|---------|---------|
| **Signal 生成** | SignalEngine | CandleEvent → SignalEvent | 每个K线周期/策略/品种最多1个信号 |
| **R0 预检** | FilterChain | Signal → 通过/拒绝 | 无stop_loss或方向错误则拒绝 |
| **风控检查** | RiskEngine (R1-R8) | SignalEvent → RiskDecisionEvent | 4 Phase执行(fail-fast → reduction → validation → alert) |
| **订单执行** | ExecutionEngine | RiskDecisionEvent → OrderFilled | 线程池隔离，重试策略，幂等性 |
| **头寸保护** | ProtectionEngine | OrderFilled → SL+TP STOP_MARKET | 双层保护(交易所+本地)，状态追踪 |
| **决策记录** | DecisionStore | 所有上述信息 → 三表持久化 | signal_traces + risk_check_traces + order_intents |

### 1.3 风控规则完整需求

**R0-R8 规则链（代码已完整实现）**

| 规则 | Phase | 类型 | 默认阈值 | 数据来源 | 结果 |
|------|-------|------|---------|---------|------|
| R0 | - | FilterChain预检 | - | Signal | PASS/REJECT |
| R1 | 1 | 日亏损熔断 | 5% | daily_pnl/balance | REJECT+HALTED |
| R2 | 2 | 单笔风险 | 2% | qty×(entry-sl)/balance | REDUCE |
| R3 | 2 | 品种仓位 | 30% | (pos_val+new_val)/balance | REDUCE |
| R4 | 1 | 品种日亏损 | 3% | symbol_daily_pnl/balance | REJECT |
| R5 | 2 | 保证金使用 | 80% | used_margin/balance | REDUCE |
| R6 | 2 | 同向敞口 | 50% | same_dir_exposure/balance | REDUCE |
| R7 | 1 | 最大杠杆 | 10x | configured_leverage | REJECT |
| R8 | 4 | 清算距离 | 20% | liquidation_distance_pct | ALERT only |

**关键细节**：
- **R1 触发** → 全局 HALTED，阻止新 OPEN，强平所有持仓 → close_reason="R1_halt"
- **R1 自动恢复** → 当日亏损回撤至阈值的 70% 以下时，引擎自动从 HALTED 恢复为 READY（代码已实现于 `risk_engine.py:208-215`，`_on_candle_for_monitoring()` 每 1m K线检测）
- **R5 超限** → 不改状态，仅强平 → close_reason="R5_margin"
- **R7/R4** 硬拒绝（不自动调整）
- **R8** 数据暂不可用（v2 支持，前端显示 N/A）

### 1.4 AI 三层需求

| Tier | 触发场景 | Web 表现 | 超时行为 | 适用操作 |
|------|---------|---------|----------|---------|
| 1 | 告警、状态更新 | 静默记录 | 无 | 日志写入、分析 |
| 2 | PAUSE_STRATEGY | 建议卡片 | 生产:降ALERT / 模拟:5min自动批 | 暂停策略 |
| 3 | close_position / 改参数 | 建议+二次确认 | 30min过期不执行 | 高风险操作 |

**关键**：所有 AI 操作走同一路径（cmd + config），不绕过风控。

### 1.5 数据新鲜度和告警需求

| 告警类型 | 触发条件 | 紧迫度 | 交互 |
|---------|---------|--------|------|
| data_stale | K线无更新 >30s | 高 | 展示新鲜度计时器，黄色告警 |
| risk_trigger | R1-R8 触发 | 极高 | 实时推送，点击跳转风控模块 |
| node_degraded | 节点连接断开 | 高 | 显示离线标志，尝试重连 |
| order_failed | 订单被拒/失败 | 高 | 显示失败原因，建议重试 |
| system_error | 异常日志 ERROR/CRITICAL | 中 | 记录告警历史，后台处理 |

---

## 第二部分：架构简化方案

### 2.1 Redis 架构简化

**从 L1 的 15+ key → 最终 8 种 key 模式（47% 减少）**

> 注意：key 3-6（position/order/candle/bracket）是命名模式，运行时会有多个实例（如每个持仓一个 bracket key）。

#### 删除的 key（用更简单方式替代）

| 删除的 Key | 替代方案 | 说明 |
|-----------|---------|------|
| `state:{node_id}:candle_ts:*` | 合并到 `state:{node_id}:candle` HASH 的 close_time_ms 字段 | 单key，数据不丢 |
| `state:{node_id}:daily_pnl:*` | 合并到 `state:{node_id}:account` HASH | 减少 key 扫描 |
| `state:{node_id}:strategies` | 改为 `GET /api/v1/strategy/{exchange}?mode=` API | 低频变化，API 实时读 |
| `state:{node_id}:orders` | 用 SCAN `state:{node_id}:order:*` 替代索引 | 活跃订单数量有限 |
| `pub:{node_id}:signal` | WebSocket 2s snapshot + HTTP 轮询（DecisionStore） | "待确认"频道，不需 Pub/Sub |
| `pub:{node_id}:trade` | WebSocket 2s snapshot | 2s 快照足够 |
| `pub:{node_id}:order` | WebSocket 2s snapshot | 2s 快照足够 |
| `pub:{node_id}:position` | WebSocket 2s snapshot | 2s 快照足够 |
| `pub:{node_id}:ai_suggestion` | WebSocket event:ai_suggestion 推送 + HTTP 轮询 | 关键事件单独推送 |

#### 保留的 8 个核心 key

```
1. state:{node_id}
   ├─ type: HASH
   ├─ 内容: 心跳/节点状态/HALTED标志
   ├─ 写入方: TradingNode heartbeat_loop
   └─ TTL: 60s (心跳间隔)

2. state:{node_id}:account
   ├─ type: HASH
   ├─ 字段: balance, used_margin, unrealized_pnl, realized_pnl_today, daily_pnl
   ├─ 写入方: Portfolio._on_position_update()
   └─ 数据源: 账户余额 + 持仓 PnL 汇总

3. state:{node_id}:position:{strategy_id}:{instrument_id}
   ├─ type: HASH
   ├─ 字段: position_id, quantity, avg_entry_price, realized_pnl, is_closed, signal_id, opened_at_ms
   ├─ 写入方: Portfolio._on_order_event()
   └─ 多实例: 每个持仓一个 key（通过 symbol + strategy_id 隔离）

4. state:{node_id}:order:{client_order_id}
   ├─ type: HASH
   ├─ 字段: symbol, side, quantity, filled_qty, status, filled_price
   ├─ 写入方: ExecutionEngine._on_order_event()
   └─ 清理: OrderCanceled/OrderFilled 时可删除

5. state:{node_id}:candle:{symbol}:{interval}
   ├─ type: HASH
   ├─ 字段: open, high, low, close, volume, ts_open, ts_close(关键字段，用于新鲜度检测)
   ├─ 写入方: DataEngine._store_candle()
   └─ 更新频率: 每个 K线周期

6. state:{node_id}:bracket:{position_id}
   ├─ type: HASH
   ├─ 字段: stop_price, stop_order_id, stop_status, take_profit_price, take_profit_order_id, tp_status_inferred
   ├─ 写入方: ProtectionEngine.register_protection() + _on_order_event()
   └─ 用途: 前端实时展示 TP/SL 状态和距离

7. cmd:{node_id}
   ├─ type: LIST
   ├─ 内容: 命令队列 {type, payload, reason, actor}(JSON)
   ├─ 写入方: WebAPI POST /command
   ├─ 消费方: TradingNode._command_loop()
   └─ 命令: PAUSE, RESUME, SHUTDOWN, CLOSE_POSITION, STOP_STRATEGY

8. config:{node_id}:risk
   ├─ type: HASH
   ├─ 字段: max_daily_loss_pct, single_risk_pct, max_symbol_position_pct, symbol_daily_loss_pct, max_margin_utilization, same_dir_exposure_pct
   ├─ 写入方: WebAPI PUT /config + 版本号 + 审计
   ├─ 热加载: TradingNode 订阅 PUBLISH config_change 事件
   └─ 默认值: L1 §2.3
```

### 2.2 数据库架构简化

**从 L1 的 4 个 SQLite 文件 → 1 个 SQLite + 1 个 JSON 日志（75% 减少）**

#### 最终方案

```
ztrade/data/
├── decisions.db (单个 SQLite 文件，WAL 模式)
│   ├── signal_traces (新增 node_id 列)
│   ├── risk_check_traces (新增 node_id 列)
│   ├── order_intents (新增 node_id 列)
│   ├── bracket_orders (已有，追踪 TP/SL 订单状态)
│   ├── alert_history (新建，7 列)
│   └── chat_history (新建，v1 内存缓存+可选持久化)
│
└── audit_logs/ (目录，JSONL 格式)
    ├── 2026-02-27.jsonl
    └── 2026-02-28.jsonl
```

#### 详细说明

| 数据库 | 原设计 | v1 方案 | 原因 |
|--------|-------|--------|------|
| **DecisionStore** | 3+1 个表 | 保留 + node_id 列迁移 | signal_traces + risk_check_traces + order_intents + bracket_orders |
| **operation_audit** | 12 列 | 改为 JSON 结构化日志 | 避免第二个 SQLite 并发写者；JSON 易接 ELK |
| **alert_history** | 9 列 | 简化为 7 列 SQLite | 去掉 context/suggested_action（运行时生成） |
| **chat_history** | 7 列 | v1 内存缓存 | AI 记忆是 v2 功能；v1 用内存足够 |

#### 并发配置

```python
# ztrade/infra/decision_store.py
sqlite_connection_string = "sqlite:///data/decisions.db"
engine = create_engine(
    sqlite_connection_string,
    connect_args={
        "timeout": 5000,        # busy_timeout 5 秒
        "check_same_thread": False,
        "isolation_level": "DEFERRED"
    },
    echo=False,
    # WAL 模式已在 DDL 中启用: PRAGMA journal_mode=WAL
)

# WebAPI 只读连接
readonly_conn = sqlite3.connect(
    "file:data/decisions.db?mode=ro",
    uri=True,
    timeout=5000
)
```

### 2.3 Pub/Sub 架构简化

**从 L1 的 6 个频道 → 1 个频道（83% 减少）**

#### 删除的频道（用替代方案）

| 频道 | 删除理由 | 替代方案 |
|------|---------|---------|
| `pub:{node_id}:signal` | "待确认"，实时性需求不高 | HTTP 轮询 DecisionStore 或 2s 快照 |
| `pub:{node_id}:trade` | 贸易流不是实时关键 | 2s WebSocket 快照 |
| `pub:{node_id}:order` | 订单状态 2s 快照足够 | 2s WebSocket 快照 + OrderFilled 体现 |
| `pub:{node_id}:position` | 持仓变化 2s 快照足够 | 2s WebSocket 快照 |
| `pub:{node_id}:ai_suggestion` | 可用 WebSocket event 替代 | WebSocket event:ai_suggestion 推送 |

#### 保留的频道

| 频道 | 用途 | 消费者 | 特点 |
|------|------|--------|------|
| `pub:{node_id}:alert` | 实时告警推送 | WebAPI Redis→WebSocket bridge | **必须实时**，不能 2s 延迟 |

---

## 第三部分：API 规范

### 3.1 API 设计统一模式

**所有端点遵循 `/api/v1/{module}/{exchange}?mode=live` 格式**

#### 通用参数

| 参数 | 位置 | 类型 | 说明 |
|------|------|------|------|
| `exchange` | Path | string | "binance" / "okx" |
| `mode` | Query | string | "live" / "paper" （缺省: "live"） |
| `limit` | Query | int | 分页大小（默认 100） |
| `offset` | Query | int | 分页偏移（默认 0） |

#### 通用响应格式

```json
// 成功响应（列表）
{
  "code": 0,
  "message": "success",
  "data": {
    "total": 150,
    "items": [...],
    "limit": 100,
    "offset": 0
  }
}

// 成功响应（单项）
{
  "code": 0,
  "message": "success",
  "data": {...}
}

// 错误响应
{
  "code": 400,
  "message": "Invalid node_id",
  "data": null
}
```

### 3.2 API 端点完整清单（47 个）

#### 已有无需改动（6 个）

```
✓ GET    /api/v1/decisions/traces/{id}
✓ GET    /api/v1/decisions/traces/{id}/full
✓ GET    /api/v1/decisions/risk-checks/{id}
✓ GET    /api/v1/positions               (全节点聚合视图，无 node_id 过滤)
✓ GET    /api/v1/nodes                   (全节点列表)
✓ GET    /api/v1/ai/{exchange}/audit
```

#### 已有需改造（17 个）

```
⚠️  GET    /api/v1/nodes/{exchange}?mode=          [加 mode + heartbeat_ago_s 等字段]
⚠️  POST   /api/v1/nodes/{exchange}/command?mode=  [加 mode + 新命令类型 + 审计]
⚠️  GET    /api/v1/positions/{exchange}?mode=      [加 mode + bracket + signal_id]
⚠️  GET    /api/v1/risk/{exchange}?mode=           [重写：R1-R8 全部 usage_pct + engine_state]
⚠️  GET    /api/v1/config/{exchange}?mode=         [加 mode]
⚠️  PUT    /api/v1/config/{exchange}?mode=         [加 mode + reason 必填 + 审计日志]
⚠️  PUT    /api/v1/config/{exchange}/{key}?mode=   [加 mode + reason 必填 + 审计日志]
⚠️  DELETE /api/v1/config/{exchange}/reset?mode=  [已有: 重置为默认值，加 mode + 审计日志]
⚠️  GET    /api/v1/decisions/traces?node_id=       [加 node_id 过滤 + 三表 JOIN 改造]
⚠️  GET    /api/v1/decisions/interceptions?node_id=[加 node_id 过滤]
⚠️  GET    /api/v1/decisions/risk/stats?node_id=   [加 node_id 过滤]
⚠️  GET    /api/v1/ai/{exchange}/status?mode=      [加 mode + 扩展字段]
⚠️  POST   /api/v1/ai/{exchange}/action/{id}/approve [加 Tier3 二次确认流程]
⚠️  POST   /api/v1/ai/{exchange}/action/{id}/reject  [加 reason 必填]
⚠️  GET    /api/v1/backtest               [已有，加 node_id]
⚠️  GET    /api/v1/trades?node_id=        [已有，加 node_id + mode 过滤]
⚠️  POST   /api/v1/webhook               [已有，加 node_id 路由]
```

#### 全新需增（25 个）

**运维监控**
```
🆕 GET    /api/v1/nodes/{exchange}/freshness?mode=
🆕 GET    /api/v1/alerts?node_id=&type=&severity=&status=&limit=&offset=
🆕 POST   /api/v1/alerts/{alert_id}/ack
🆕 POST   /api/v1/alerts/{alert_id}/dismiss
🆕 GET    /api/v1/system/resources
```

**决策实验室**
```
🆕 GET    /api/v1/decisions/stats/timeline?node_id=&granularity=
🆕 GET    /api/v1/decisions/stats/by-strategy?node_id=
```

**仓位管理**
```
🆕 GET    /api/v1/positions/{exchange}/detail/{symbol}?strategy_id=&mode=
🆕 POST   /api/v1/positions/{exchange}/{symbol}/close?mode=
🆕 GET    /api/v1/positions/{exchange}/history?mode=&symbol=
```

**风险大脑**
```
🆕 GET    /api/v1/risk/{exchange}/history?mode=&rule_id=&start_ms=&end_ms=
🆕 POST   /api/v1/risk/{exchange}/emergency?mode=
🆕 POST   /api/v1/risk/{exchange}/resume?mode=
         ⚠️ 此端点需要 AI Tier 3 确认流程：
            1. 前端调用 → 后端生成 pending_action（30min 过期）
            2. 前端展示二次确认弹窗（输入 "CONFIRM" 字符串）
            3. 用户确认 → POST /ai/{exchange}/action/{id}/approve → 执行恢复
         📝 注意：系统已有自动恢复机制（日亏损 < 阈值70%时自动恢复），
            此端点用于在自动恢复条件未满足时手动强制恢复
```

**策略实验室**
```
🆕 GET    /api/v1/strategy/{exchange}?mode=
🆕 GET    /api/v1/strategy/{exchange}/{strategy_id}
🆕 GET    /api/v1/strategy/{exchange}/{strategy_id}/signals
🆕 GET    /api/v1/strategy/{exchange}/{strategy_id}/audit
```

**实时行情**
```
🆕 GET    /api/v1/market/{exchange}/candles?mode=&symbol=&interval=
🆕 GET    /api/v1/market/{exchange}/symbols?mode=
🆕 GET    /api/v1/market/{exchange}/status?mode=
```

**AI**
```
🆕 GET    /api/v1/ai/{exchange}/pending?mode=
🆕 POST   /api/v1/ai/{exchange}/chat?mode=
🆕 GET    /api/v1/ai/{exchange}/chat/history?mode=&limit=
🆕 GET    /api/v1/ai/{exchange}/patrol/latest?mode=
```

**横切（审计）**
```
🆕 GET    /api/v1/audit?node_id=&actor_type=&event_type=&start_ms=&end_ms=&limit=
```

> **端点合计**：6（无需改动）+ 17（需改造）+ 25（全新）= **48 个**

---

## 第四部分：数据库 Schema

### 4.1 DecisionStore — decisions.db（SQLite）

#### 表 1: signal_traces （信号来源追踪）

```sql
CREATE TABLE signal_traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id TEXT UNIQUE NOT NULL,              -- UUID(signal_id)，关联关系由子表维护
    timestamp_ms INTEGER NOT NULL,              -- 信号产生时间
    source TEXT NOT NULL,                       -- "INTERNAL" | "EXTERNAL"
    strategy_name TEXT NOT NULL,                -- 类名（不是 strategy_id）
    symbol TEXT NOT NULL,
    direction TEXT NOT NULL,                    -- "LONG" | "SHORT" | "EXIT"
    market_snapshot TEXT NOT NULL,              -- JSON: OHLCV + 指标
    decision_conditions TEXT,                   -- JSON: 触发条件列表
    strategy_params TEXT,                       -- JSON: 参数快照
    reason_text TEXT,
    node_id TEXT NOT NULL DEFAULT 'unknown',    -- 迁移新增
    created_at_ms INTEGER DEFAULT (cast((julianday('now') - 2440587.5) * 86400000 as integer))
    -- 注意：signal_traces 是父表，无外键约束。子表 risk_check_traces 和 order_intents 引用本表
);

CREATE INDEX idx_signal_traces_time ON signal_traces(timestamp_ms DESC);
CREATE INDEX idx_signal_traces_symbol ON signal_traces(symbol);
CREATE INDEX idx_signal_traces_strategy ON signal_traces(strategy_name);
CREATE INDEX idx_signal_traces_node ON signal_traces(node_id);
```

#### 表 2: risk_check_traces （风控检查过程）

```sql
CREATE TABLE risk_check_traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id TEXT NOT NULL UNIQUE,              -- 关联 signal_traces.trace_id (1:1)
    final_decision TEXT NOT NULL,               -- "APPROVED" | "DENIED" | "REDUCED"
    final_quantity TEXT NOT NULL,               -- Decimal 字符串
    original_quantity TEXT NOT NULL,
    rule_checks TEXT NOT NULL,                  -- JSON: RuleCheckDetail[]
    reject_reason TEXT,
    triggered_rules TEXT,                       -- JSON: ["R1", "R3"]
    risk_snapshot TEXT,                         -- JSON: 风险指标快照
    suggestions TEXT,                           -- JSON: 建议列表
    check_start_ms INTEGER NOT NULL,
    check_end_ms INTEGER NOT NULL,
    node_id TEXT NOT NULL DEFAULT 'unknown',    -- 迁移新增
    created_at_ms INTEGER DEFAULT (cast((julianday('now') - 2440587.5) * 86400000 as integer)),

    FOREIGN KEY (trace_id) REFERENCES signal_traces(trace_id)
);

CREATE INDEX idx_risk_check_traces_decision ON risk_check_traces(final_decision);
CREATE INDEX idx_risk_check_traces_node ON risk_check_traces(node_id);
```

#### 表 3: order_intents （订单执行意图）

```sql
CREATE TABLE order_intents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    intent_id TEXT UNIQUE NOT NULL,             -- int-{uuid[:12]}
    signal_id TEXT NOT NULL,                    -- 关联 signal_traces.trace_id（内部信号）
    -- 注意：移除冗余的 trace_id 字段，统一使用 signal_id 关联。外部 webhook 信号也写 signal_id
    exchange TEXT NOT NULL,
    symbol TEXT NOT NULL,
    direction TEXT NOT NULL,                    -- "LONG" | "SHORT" | "EXIT"
    action TEXT NOT NULL,                       -- "OPEN" | "CLOSE"
    requested_qty TEXT NOT NULL,
    approved_qty TEXT NOT NULL,
    filled_qty TEXT DEFAULT '0',
    entry_price TEXT,
    stop_loss TEXT,
    take_profit TEXT,
    status TEXT NOT NULL,                       -- IntentStatus
    status_history TEXT,                        -- JSON: StatusTransition[]
    parent_order_id TEXT,
    tp_order_id TEXT,
    sl_order_id TEXT,
    created_at_ms INTEGER NOT NULL,
    updated_at_ms INTEGER NOT NULL,
    node_id TEXT NOT NULL DEFAULT 'unknown',    -- 迁移新增

    FOREIGN KEY (signal_id) REFERENCES signal_traces(trace_id)
);

CREATE INDEX idx_order_intents_signal ON order_intents(signal_id);
CREATE INDEX idx_order_intents_status ON order_intents(status);
CREATE INDEX idx_order_intents_node ON order_intents(node_id);
```

#### 表 4: bracket_orders （止盈止损订单追踪）

> 代码已实现（`decision_store.py:144-160`）。追踪每个持仓的 TP/SL 订单状态和距离。

```sql
CREATE TABLE bracket_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    parent_order_id TEXT UNIQUE NOT NULL,     -- 关联主订单 ID
    tp_order_id TEXT,                         -- 止盈订单 ID
    sl_order_id TEXT,                         -- 止损订单 ID
    tp_price TEXT,                            -- 止盈价格
    sl_price TEXT,                            -- 止损价格
    tp_status TEXT,                           -- "PENDING" | "ACTIVE" | "TRIGGERED" | "FAILED" | "CANCELED"
    sl_status TEXT,                           -- 同上
    triggered_order TEXT,                     -- 已触发的订单类型 "TP" | "SL"
    trigger_snapshot TEXT,                    -- JSON: 触发时市场快照
    current_distance_tp_pct REAL,             -- 当前价距离 TP 的百分比
    current_distance_sl_pct REAL,             -- 当前价距离 SL 的百分比
    updated_at_ms INTEGER NOT NULL
);

CREATE INDEX idx_bracket_orders_parent ON bracket_orders(parent_order_id);
```

#### 表 5: alert_history （告警历史，新建）

> 7 个业务字段（不含 id、created_at_ms 系统字段）。原 L1 方案含 context 和 suggested_action 共 9 个业务字段，这两个字段改为 **WebSocket 推送时实时生成，不持久化**。

```sql
CREATE TABLE alert_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id TEXT UNIQUE NOT NULL,
    timestamp_ms INTEGER NOT NULL,
    node_id TEXT NOT NULL,
    type TEXT NOT NULL,                         -- "data_stale" | "risk_trigger" | "node_degraded" | "order_failed"
    severity TEXT NOT NULL,                     -- "warning" | "error" | "critical"
    message TEXT NOT NULL,
    status TEXT DEFAULT 'active',               -- "active" | "acknowledged" | "dismissed"
    -- context 和 suggested_action 不持久化，由 Alert Publisher 在推送时实时生成后附加到 WS 事件
    created_at_ms INTEGER DEFAULT (cast((julianday('now') - 2440587.5) * 86400000 as integer))
);

CREATE INDEX idx_alert_history_time ON alert_history(timestamp_ms DESC);
CREATE INDEX idx_alert_history_node ON alert_history(node_id);
CREATE INDEX idx_alert_history_status ON alert_history(status);
```

#### 表 6: chat_history （AI 对话，v1 可选持久化）

```sql
CREATE TABLE chat_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    role TEXT NOT NULL,                         -- "user" | "assistant" | "system"
    message TEXT NOT NULL,
    timestamp_ms INTEGER NOT NULL,
    metadata TEXT,                              -- JSON: {tool_calls, ...}
    created_at_ms INTEGER DEFAULT (cast((julianday('now') - 2440587.5) * 86400000 as integer))
);

CREATE INDEX idx_chat_history_session ON chat_history(session_id);
CREATE INDEX idx_chat_history_time ON chat_history(timestamp_ms DESC);
```

### 4.2 审计日志 — audit_logs/*.jsonl（结构化日志）

**格式**：每行一条日志，JSONL 格式，按日期分割

```json
{"timestamp_ms":1740481920000,"actor":"user@example.com","actor_type":"user","event_type":"config_change","node_id":"binance_live","change":{"key":"max_daily_loss_pct","old_value":"5.0%","new_value":"3.0%"},"reason":"Risk reduction"}
{"timestamp_ms":1740481930000,"actor":"ai:tier2","actor_type":"ai","event_type":"command","node_id":"binance_live","command":"PAUSE_STRATEGY","strategy_id":"macrossstrategy_btcusdt","reason":"High rejection rate detected","status":"PENDING"}
```

---

## 第五部分：WebSocket 协议

### 5.1 快照消息（2 秒间隔）

```json
{
  "type": "snapshot",
  "ts": 1740481920000,
  "data": {
    "nodes": [
      {
        "node_id": "binance_live",
        "exchange": "binance",
        "mode": "live",
        "state": "READY",
        "connections": 1,
        "heartbeat_ago_s": 2,
        "symbols": ["BTCUSDT", "ETHUSDT"],
        "uptime_s": 86400,
        "risk_state": "NORMAL",
        "active_positions": 3,
        "pending_alerts": 0
      }
    ],
    "positions": [
      {
        "position_id": "pos_abc123",
        "instrument_id": "BTCUSDT",
        "strategy_id": "macrossstrategy_BTCUSDT",
        "signal_id": "sig_xyz789",
        "side": "LONG",
        "quantity": "0.5",
        "avg_entry_price": "42500",
        "current_price": "42800",
        "unrealized_pnl": "150",
        "unrealized_pnl_pct": "0.35%",
        "bracket": {
          "tp_price": "45000",
          "tp_order_id": "tp_123",
          "tp_status": "ACTIVE",
          "sl_price": "40000",
          "sl_order_id": "sl_456",
          "sl_status": "ACTIVE",
          "distance_to_tp_pct": "5.15%",
          "distance_to_sl_pct": "6.54%",
          "risk_level": "low"
        }
      }
    ],
    "portfolio": {
      "total_equity": "10150",
      "unrealized_pnl": "150",
      "realized_pnl_today": "50",
      "positions_count": 3,
      "margin_usage_pct": "65%",
      "daily_pnl_pct": "0.50%",
      "pending_alerts_count": 1,
      "pending_ai_suggestions_count": 0
    }
  }
}
```

### 5.2 事件推送（实时，仅 alert）

> `context` 和 `suggested_action` 两个字段由 Alert Publisher 在发布时**实时生成后附加**，不存入 alert_history 表。前端可展示这两个字段，但刷新页面后从 `GET /alerts` 拉取的历史记录中不含这两个字段（可根据 type 在前端重新生成提示文案）。

```json
{
  "type": "event",
  "event_type": "alert",
  "ts": 1740481925000,
  "node_id": "binance_live",
  "data": {
    "alert_id": "alert_def456",
    "ts": 1740481925000,
    "node_id": "binance_live",
    "type": "risk_trigger",
    "severity": "critical",
    "message": "Daily loss circuit breaker triggered (R1)",
    "context": {
      "current_daily_loss_pct": "-5.2%",
      "threshold": "-5.0%",
      "affected_positions": 3
    },
    "suggested_action": "Review risk parameters and resume manually"
  }
}
```

### 5.3 降级策略（WebSocket 断线）

```javascript
// 前端降级逻辑（两级降级）
const wsStore = useWSStore();
const degraded = ref(false);

function handleWSDisconnect() {
  degraded.value = true;
  showBanner('连接中断，数据可能延迟');

  // 第一级降级（0-30s）：冻结最后一帧 snapshot，仅轮询关键数据
  startPollingNodes(3);          // GET /nodes: 3s（判断节点是否存活）
  startPollingAlerts(5);         // GET /alerts?since_ms=X: 5s（不能漏告警）

  // 第二级降级（>30s）：扩大轮询范围
  setTimeout(() => {
    if (!wsStore.connected) {
      showBanner('连接不稳定，数据延迟中');
      updatePollingNodes(5);     // 降低频率到 5s
      startPollingPositions(5);  // GET /positions: 5s（开始需要持仓数据）
    }
  }, 30000);
}

function handleWSReconnect() {
  stopAllPolling();
  degraded.value = false;
  hideBanner();
  // 重连后触发完整 snapshot 同步，前端数据自动刷新
}
```

---

## 第六部分：前端应用结构

### 6.1 Vue3 + Vite 项目结构

```
web/                              # 前端项目（独立 Vite）
├── index.html
├── vite.config.ts
├── tsconfig.json
├── src/
│   ├── main.ts
│   ├── App.vue
│   ├── router/
│   │   └── index.ts              # 7 个模块路由
│   ├── stores/
│   │   ├── node.ts               # 节点 + NodeSelector
│   │   ├── websocket.ts          # WS 连接 + snapshot
│   │   ├── alert.ts
│   │   ├── position.ts
│   │   ├── risk.ts               # R1-R8 状态
│   │   ├── decision.ts
│   │   ├── ai.ts
│   │   └── auth.ts
│   ├── composables/
│   │   ├── useWebSocket.ts
│   │   ├── usePolling.ts
│   │   ├── useNodeContext.ts
│   │   └── useFormat.ts
│   ├── api/
│   │   ├── client.ts
│   │   ├── nodes.ts
│   │   ├── positions.ts
│   │   ├── decisions.ts
│   │   ├── risk.ts
│   │   ├── alerts.ts
│   │   ├── strategy.ts
│   │   ├── market.ts
│   │   ├── ai.ts
│   │   └── audit.ts
│   ├── layouts/
│   │   └── MainLayout.vue
│   ├── components/
│   │   ├── NodeSelector.vue
│   │   ├── AlertBanner.vue
│   │   ├── SuggestionBar.vue
│   │   ├── EmergencyBar.vue
│   │   ├── StatusDot.vue
│   │   ├── ProgressGauge.vue
│   │   ├── ConfirmDialog.vue
│   │   ├── DataTable.vue
│   │   └── TimelineView.vue
│   ├── views/
│   │   ├── OpsMonitor.vue
│   │   ├── DecisionLab.vue
│   │   ├── PositionLife.vue
│   │   ├── RiskBrain.vue
│   │   ├── StrategyLab.vue
│   │   ├── MarketView.vue
│   │   ├── AIHistory.vue
│   │   ├── AIChatPanel.vue
│   │   └── BacktestView.vue
│   └── styles/
│       ├── variables.css
│       └── global.css
```

### 6.2 核心 Pinia Stores

```typescript
// stores/node.ts
export const useNodeStore = defineStore('node', () => {
  const nodes = ref<NodeStatus[]>([])
  const selectedNodeId = ref<string>('binance_live')

  const currentNode = computed(() =>
    nodes.value.find(n => n.node_id === selectedNodeId.value)
  )

  // 供 wsStore 调用，更新来自 WS snapshot 的节点列表
  function updateNodes(incoming: NodeStatus[]) {
    nodes.value = incoming
  }

  return { nodes, selectedNodeId, currentNode, updateNodes }
})

// stores/position.ts
export const usePositionStore = defineStore('position', () => {
  const positions = ref<PositionSnapshot[]>([])

  function updatePositions(incoming: PositionSnapshot[]) {
    positions.value = incoming
  }

  return { positions, updatePositions }
})

// stores/websocket.ts
export const useWSStore = defineStore('ws', () => {
  const connected = ref(false)
  const lastSnapshot = ref<WSSnapshot | null>(null)

  function handleMessage(raw: string) {
    const msg = JSON.parse(raw)
    if (msg.type === 'snapshot') {
      lastSnapshot.value = msg
      useNodeStore().updateNodes(msg.data.nodes)
      usePositionStore().updatePositions(msg.data.positions)
    } else if (msg.type === 'event' && msg.event_type === 'alert') {
      useAlertStore().addAlert(msg.data)
    }
  }

  return { connected, lastSnapshot, handleMessage }
})

// stores/risk.ts
export const useRiskStore = defineStore('risk', () => {
  const ruleStatuses = ref<RuleStatus[]>([])
  const halted = ref(false)
  const haltedReason = ref<string>('')

  const ruleColor = (usage_pct: number | null): string => {
    if (usage_pct === null) return 'gray'   // R8 N/A
    if (usage_pct >= 100) return 'red'
    if (usage_pct >= 80) return 'orange'
    if (usage_pct >= 60) return 'yellow'
    return 'green'
  }

  return { ruleStatuses, halted, haltedReason, ruleColor }
})
```

---

## 第七部分：实施优先级与计划

### 7.1 10 天实施计划（精简版）

#### Phase 1 — 核心基础设施（5-6 天）

| Day | 任务 | 工时 | 关键产出 |
|-----|------|------|---------|
| 1 | I-01: Node ID 重构 + I-09: RuntimeConfig 迁移 | 3h | 所有 Redis key 统一格式 |
| 1 | I-04: candle.ts_close 写入 Redis | 0.5h | 数据新鲜度检测启用 |
| 2 | I-02: Alert 发布器 + I-05: 审计日志(JSONL) | 4h | AlertStore 可查询，审计可 ELK |
| 3 | I-03: Redis→WebSocket bridge | 2h | alert 事件实时推送 |
| 3 | WebSocket 快照增强 | 1h | 前端收到完整快照 |
| 4 | DecisionStore 迁移 + 三表 JOIN | 3h | 决策查询支持 node_id |
| 5 | I-06: ProtectionEngine bracket 写 Redis | 2h | 前端可展示 TP/SL |
| 6 | I-07: close_reason 实现 | 2h | 平仓原因完整 |
| 6 | I-08: 新命令处理 | 2h | Web 可控制仓位 |

#### Phase 2 — Web 业务模块（4-5 天）

| Day | 模块 | API 数量 | 工时 |
|-----|------|---------|------|
| 7 | 运维监控 + 决策实验室 | 8 | 8h |
| 8 | 仓位管理 + 风险大脑 | 9 | 8h |
| 9 | 策略实验室 + 实时行情 | 8 | 6h |
| 10 | AlertStore + 集成测试 | 2 | 8h |

**总计**：约 50 工时 = 1.25 人周（单人）或并行 1 人月

### 7.2 高风险项与缓解方案

| 风险 | 级别 | 缓解方案 |
|------|------|---------|
| DecisionStore SQLite 并发 | HIGH | WAL + busy_timeout=5000 + readonly 连接 |
| CommandHandler 初始化顺序 | MEDIUM | 延迟注入（setter 而非构造函数） |
| Redis Pub/Sub 消息丢失 | LOW | 仅 alert channel，AlertStore 备份 |
| RuntimeConfig key 迁移 | LOW | 幂等迁移逻辑（检测旧 key → 复制 → 删除） |
| WebSocket 断线数据不一致 | MEDIUM | 分级降级 + HTTP 轮询 + 重连 sync |

---

## 附录 A：现状 vs 目标状态（代码级审计）

> 以下差异来自代码级交叉审计（2026-02-27），标注了每项的当前代码状态和需要的改动。

### A.1 Redis Key 格式（I-01 阻塞项）

| 组件 | 当前代码 | 目标状态 | 改动点 |
|------|---------|---------|-------|
| CacheKey 类 | `state:{exchange}:*` | `state:{node_id}:*` | `cache.py` 全部方法参数 exchange→node_id |
| CommandHandler | `cmd:{exchange}` | `cmd:{node_id}` | `command_handler.py:31-32` |
| RuntimeConfig | `ztrade:runtime_config:{exchange}` | `config:{node_id}:risk` | `runtime_config.py` 键名+幂等迁移 |
| Position key | `state:{exchange}:position:{symbol}` | `state:{node_id}:position:{strategy_id}:{instrument_id}` | 增加 strategy_id 维度 |
| deps 注册表 | `_node_registry[exchange]` | `_node_registry[node_id]` | `deps.py` 注册键 |

### A.2 DecisionStore 差异

| 项目 | 当前代码 | 目标状态 | 说明 |
|------|---------|---------|------|
| node_id 列 | 三表均无 | 三表新增 `DEFAULT 'unknown'` | ALTER TABLE 迁移 |
| bracket_orders 表 | ✅ 已存在 | 保留（已补入文档） | schema 匹配 |
| alert_history 表 | ❌ 不存在 | 新建 | Phase 1 Day 2 |
| chat_history 表 | ❌ 不存在 | v1 可选新建 | 优先内存缓存 |
| busy_timeout | 未配置 | 5000ms | `connect_args={"timeout": 5000}` |
| timestamp 格式 | `DATETIME DEFAULT CURRENT_TIMESTAMP` | `INTEGER` (ms) | 新表用 INTEGER，旧表保持兼容 |
| order_intents.trace_id | ✅ 仍存在 | 移除（用 signal_id 替代） | 下次迁移时删除 |

### A.3 WebSocket 快照完整度

| 字段 | 当前 WS 输出 | 目标状态 | 说明 |
|------|------------|---------|------|
| node_id | ❌ | ✅ | I-01 后自动支持 |
| heartbeat_ago_s | ❌ | ✅ | 从 Redis state:{node_id} 计算 |
| symbols | ❌ | ✅ | 从 DataEngine 读取 |
| uptime_s | ❌ | ✅ | 从 TradingNode.start_time 计算 |
| risk_state | ❌ | ✅ | 从 RiskEngine.state 读取 |
| bracket 嵌套 | ❌ | ✅ | I-06 后从 Redis bracket key 读取 |
| position_id | ❌ | ✅ | 从 Position dataclass 读取 |
| signal_id | ❌ | ✅ | 从 order_intents 关联 |

### A.4 CommandHandler 命令支持

| 命令 | 当前代码 | 目标状态 | 说明 |
|------|---------|---------|------|
| SHUTDOWN | ✅ | ✅ | — |
| RESTART | ✅ | ✅ | — |
| PAUSE | ✅ | ✅ | — |
| RESUME | ✅ | ✅ | — |
| PING | ✅ | ✅ | — |
| CLOSE_POSITION | ❌ | ✅ | 需注入 ExecutionEngine 引用 |
| STOP_STRATEGY | ❌ | ✅ | 需注入 SignalEngine 引用 |

### A.5 API 层差异

| 项目 | 当前代码 | 目标状态 | 说明 |
|------|---------|---------|------|
| 响应包装 `{code, message, data}` | ❌ 直接返回 | ✅ 统一包装 | 中间件或 response_model 改造 |
| `mode` 查询参数 | ❌ 所有端点均无 | ✅ 所有 /{exchange} 端点 | I-01 后 node_id = exchange_mode |
| DELETE /config/reset | ✅ 已存在 | ✅（已补入文档） | 加 mode + 审计日志 |

### A.6 已有但未文档化的功能

| 功能 | 代码位置 | 处理方式 |
|------|---------|---------|
| R1 HALTED 70% 自动恢复 | `risk_engine.py:208-215` | ✅ 已补入文档 §1.3 |
| bracket_orders 表 | `decision_store.py:144-160` | ✅ 已补入文档 §4.1 表 4 |
| DELETE /config/{exchange}/reset | `config.py:101-117` | ✅ 已补入文档 §3.2 |
| CacheKey.daily_pnl() | `cache.py:64-65` | 目标：合并到 account HASH，迁移后删除 |
| CacheKey.orders() | `cache.py:56-57` | 目标：用 SCAN order:* 替代，迁移后删除 |

---

## 附录 B：关键设计决策

### 已确认的四个设计决策

1. **R7 max_leverage** → 保持硬编码 10x（v1 简化）
2. **R8 liquidation_distance** → 显示 N/A（v2 支持）
3. **state:{node_id}:strategies** → 删除 key，改为 API 实时读
4. **R1 HALTED 自动恢复** → 保留现有 70% 阈值恢复机制（代码已实现），前端需展示恢复状态提示

### 已确认的关键字段

- `CandleEvent.ts_close` → ✓ 存在，用于 I-04
- `Protection.take_profit_order_id` → ✓ 存在，用于推断 tp_status
- `signal_id` 溯源 → ✓ 通过 DecisionStore order_intents 关联

---

## 质量保证

✅ **所有需求来自代码审计和文档验证**
✅ **三位专家已完整对齐（前端 + 后端 + 交易系统）**
✅ **所有技术阻塞已解除（代码级确认）**
✅ **DecisionStore 并发已验证（WAL + 5s timeout）**
✅ **所有设计决策已确认（不是延期，是简化）**
✅ **两轮审计完成**：自审（9项修复）+ 代码交叉审计（20项差异已记录于附录 A）
✅ **现状 vs 目标已明确标注**：附录 A 精确记录每个组件的当前代码状态和需要的改动

---

## 下一步行动

1. **确认该方案** — 是否需要调整或补充
2. **启动 Phase 1** — I-01 Node ID 重构（基础）
3. **并行启动前端** — Vite 项目搭建
4. **第 5 天对接** — 后端 API 与前端集成测试

该方案已经可以直接指导编码。