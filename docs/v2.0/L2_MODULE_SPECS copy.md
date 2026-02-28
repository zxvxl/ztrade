# L2：模块接口契约

> **版本**: 2.0  
> **日期**: 2026-02-25  
> **规则依赖**: `L1_FOUNDATION.md`（所有命名、Key、Schema 以 L1 为准）  
> **讨论依据**: `WEB_PLATFORM_DISCUSSION.md`（D-01 ~ D-21）

---

## 一、模块全景

```
┌─────────────────────────────────────────────────────────────────┐
│                      P0 基础设施层                                │
│  Node ID · Redis Bridge · 告警标准化 · 数据新鲜度 · 操作审计     │
├─────────────────────────────────────────────────────────────────┤
│            P2 业务模块（依赖 P0 + P1）                           │
│                                                                   │
│  ┌─────────────┐  ┌──────────────┐  ┌──────────────┐            │
│  │ 运维监控中枢 │  │ 决策信号实验室 │  │ 仓位生命周期  │            │
│  │  (首页)      │  │              │  │              │            │
│  └──────┬──────┘  └──────┬───────┘  └──────┬───────┘            │
│         │                │                  │                     │
│  ┌──────▼──────┐  ┌──────▼───────┐  ┌──────▼───────┐            │
│  │ 风险合规大脑 │  │  策略实验室   │  │  AI 交易员   │            │
│  └─────────────┘  └──────────────┘  └──────────────┘            │
│                                                                   │
│  ┌──────────────┐                                                │
│  │  实时行情     │  ← 运维监控 data_stale 跳转入口               │
│  └──────────────┘                                                │
├─────────────────────────────────────────────────────────────────┤
│            P1 底层数据补全                                        │
│  Bracket 写 Redis · close_reason · DYNAMIC_CONFIG               │
└─────────────────────────────────────────────────────────────────┘
```

**模块间跳转**（D-03，URL query params 传递上下文）：

```
运维监控 ──risk_trigger告警──▶ 风险大脑(?node_id=&rule_id=)
运维监控 ──data_stale告警───▶ 实时行情(?node_id=&symbol=)
风险大脑 ──触发历史────────▶ 决策实验室(?trace_id=&rule_id=)
决策实验室 ──订单结果───────▶ 仓位管理(?node_id=&order_id=)
仓位管理 ──开仓原因────────▶ 决策实验室(?trace_id=)
仓位管理 ──SL逼近──────────▶ 风险大脑(?node_id=&highlight=R5)
```

---

## 二、运维监控中枢

> 值班人员打开 Web 第一眼看到的页面。10 秒内判断系统是否正常。

**不负责**：修复故障、计算引擎逻辑、重算指标。

### 数据流

| 方向 | Key / 端点 | 用途 |
|------|-----------|------|
| 读 | `state:{node_id}` | 节点心跳、连接状态 |
| 读 | `state:{node_id}:candle_ts:*` | K线新鲜度 |
| 订阅 | `pub:{node_id}:alert` → WebSocket | 实时告警 |
| 写 | `cmd:{node_id}` PAUSE | 紧急停止 |

### API 契约

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/api/v1/nodes` | 所有活跃节点列表 |
| GET | `/api/v1/nodes/{exchange}?mode=` | 单节点详情 |
| GET | `/api/v1/nodes/{exchange}/freshness?mode=` | 数据新鲜度报告 |
| POST | `/api/v1/nodes/{exchange}/command?mode=` | 下发控制命令 |
| GET | `/api/v1/alerts?node_id=&type=&severity=&status=` | 告警历史查询 |
| POST | `/api/v1/alerts/{alert_id}/ack` | 确认告警 |
| POST | `/api/v1/alerts/{alert_id}/dismiss` | 关闭告警 |
| GET | `/api/v1/alerts/summary` | 告警数量汇总 |
| GET | `/api/v1/system/resources` | Redis 资源状态 |

**关键响应 Schema**：

- `NodeDetailOut`：node_id, exchange, mode, state, connections, heartbeat_ago_s, symbols, uptime_s, risk_state, active_positions, pending_alerts
- `FreshnessReport`：node_id, items[{symbol, interval, stale_s, status}], summary
- `AlertItem`：alert_id, ts, node_id, type, severity, message, context, suggested_action, status

### 前端组件

| 组件 | 数据来源 | 刷新方式 |
|------|---------|---------|
| GlobalStatusBar | WS snapshot 聚合 | 2s |
| NodeGrid（节点卡片） | WS snapshot nodes | 2s |
| FreshnessTable | HTTP /freshness | 5s 轮询 |
| AlertFeed | HTTP 初始 + WS event:alert 追加 | 实时 |
| SystemFooter | HTTP /system/resources | 60s 轮询 |

### 验收标准

| 编号 | 条件 |
|------|------|
| A-01 | binance_live + binance_paper 并行，NodeGrid 两张卡独立 |
| A-02 | 心跳超 30s，显示红色指示 |
| A-03 | K线延迟 >30s，FreshnessTable 标红 + AlertFeed 收到 data_stale |
| A-04 | risk_trigger 告警 `→风险大脑` 跳转正确 |
| A-05 | 知晓/关闭告警状态持久化 |
| A-06 | 紧急停止写审计 |
| A-07 | WS 断线降级为 HTTP 轮询，显示黄色 Banner |

---

## 三、决策与信号实验室

> 打破决策黑箱。30 秒内找到「为什么开仓」的完整因果链。

**不负责**：重算指标、重跑风控、写 Redis、执行交易。  
**唯一数据源**：DecisionStore（SQLite）。

### 数据流

| 方向 | 来源 | 用途 |
|------|------|------|
| 读 | DecisionStore signal_traces + risk_check_traces + order_intents（JOIN） | 信号列表 + 详情 |
| 订阅 | WS event:signal（待实现，降级：5s 轮询） | 实时新信号 |

### API 契约

| 方法 | 路径 | 说明 | 状态 |
|------|------|------|------|
| GET | `/api/v1/decisions/traces?node_id=&symbol=&strategy_name=&direction=&decision=&start_ms=&end_ms=&limit=&offset=` | 信号摘要列表（JOIN 消除 N+1，返回 total）。`strategy_name` 与 DecisionStore 列名一致 | 改造 |
| GET | `/api/v1/decisions/traces/{id}` | 信号详情（含市场快照） | 不变 |
| GET | `/api/v1/decisions/traces/{id}/full` | 完整决策链路 | 不变 |
| GET | `/api/v1/decisions/risk-checks/{id}` | 风控逐条详情 | 不变 |
| GET | `/api/v1/decisions/risk/stats?node_id=` | 风控统计 | 加 node_id |
| GET | `/api/v1/decisions/interceptions?node_id=` | 拦截列表 | 加 node_id |
| GET | `/api/v1/decisions/stats/timeline?granularity=hour&node_id=` | **新增** 时间分布 | 新增 |
| GET | `/api/v1/decisions/stats/by-strategy?node_id=` | **新增** 策略聚合 | 新增 |

**关键查询改造**：`list_signal_summaries()` 使用三表 JOIN（signal_traces + risk_check_traces + order_intents），一次返回摘要。注意列名以 L1 §6.1 为准：`s.trace_id`、`s.timestamp_ms`、`s.strategy_name`、`r.final_decision`、`i.signal_id`。

**响应 Schema**：

- `SignalListOut`：total, items[SignalSummaryOut]
- `SignalSummaryOut`：trace_id, timestamp_ms, symbol, strategy_name, direction, source, decision, reject_reason, triggered_rules, intent_status
- `TimelineStatsOut`：granularity, buckets[{bucket_start_ms, total, approved, denied, reduced, approval_rate}]

### 前端核心：DecisionDetailPanel

竖向四层（从因到果）：
1. **信号元信息**：时间、品种、策略、方向、来源
2. **触发条件**：decision_conditions 按 importance 排序展示
3. **风控检查**：R1-R8 进度条（usage_pct 驱动颜色），最终决策
4. **订单意图**：状态时间线，跳转仓位管理

### 验收标准

| 编号 | 条件 |
|------|------|
| A-01 | DENIED 信号点开可见拒绝规则和阈值/实际值 |
| A-02 | decision=DENIED 过滤只返回 DENIED |
| A-03 | 100 条查询只执行 1 次 SQL（JOIN） |
| A-04 | ?trace_id=xxx 直接展开对应详情 |
| A-05 | ?rule_id=R1 自动过滤被 R1 拦截的信号 |

---

## 四、仓位生命周期管理

> 开仓后不再是断线风筝。信号触发到最终平仓的完整状态时间线。

**不负责**：计算 P&L 引擎逻辑（WebAPI 做 `(current_price - avg_entry) × qty` 一次乘法）、执行 TP/SL 逻辑。

### 数据流

| 方向 | Key / 来源 | 用途 |
|------|-----------|------|
| 读 | `state:{node_id}:position:*` | 活跃持仓 |
| 读 | `state:{node_id}:bracket:{position_id}` | TP/SL 距离 |
| 读 | `state:{node_id}:candle:{symbol}:1m` | 最新价格（算 P&L） |
| 读 | DecisionStore | 信号溯源 |
| 写 | `cmd:{node_id}` CLOSE_POSITION | 手动平仓 |
| 写 | operation_audit | 审计 |

### API 契约

| 方法 | 路径 | 说明 | 状态 |
|------|------|------|------|
| GET | `/api/v1/positions?exchange=&mode=` | 所有节点活跃持仓（含 bracket） | 增强 |
| GET | `/api/v1/positions/{exchange}?mode=` | 单节点活跃持仓 | 增强 |
| GET | `/api/v1/positions/{exchange}/detail/{symbol}?strategy_id=&mode=` | 完整生命周期 + 时间线 | **新增** |
| POST | `/api/v1/positions/{exchange}/{symbol}/close` | 手动平仓（reason 必填） | **新增** |
| GET | `/api/v1/positions/{exchange}/history?mode=&symbol=` | 已平仓历史 | **新增** |

**响应 Schema**：

- `PositionDetailOut`：node_id, instrument_id, strategy_id, side, quantity, avg_entry_price, current_price, unrealized_pnl, unrealized_pnl_pct, position_id, signal_id, opened_at_ms, requested_qty, filled_qty, fill_pct, bracket(BracketSummary), risk_level
- `BracketSummary`：tp_price, sl_price, tp_status, sl_status, distance_to_tp_pct, distance_to_sl_pct, triggered_order, close_reason

**risk_level 计算**（注意检查顺序）：

```
SL 距离 < 1%          → danger
SL 距离 < 3%          → warning
浮亏 < -5%            → danger    （先检查 -5%）
浮亏 < -2%            → warning   （再检查 -2%）
其他                   → safe
```

**Redis 降级读取**：当 node 不在 in-process registry 时，从 Redis `state:{node_id}:position:*` 直接读取。

### 前端核心

| 组件 | 说明 |
|------|------|
| PortfolioSummaryBar | 总浮盈亏、持仓数、保证金使用率 |
| PositionTable | 列表，danger 行红色闪烁 |
| PositionDetailPanel | 四段：头部信息 / TP-SL 可视化 / 开仓原因 / 时间线 |

### 验收标准

| 编号 | 条件 |
|------|------|
| A-01 | bracket 每 5s 更新一次 Redis |
| A-02 | SL < 1% 行背景红色闪烁 |
| A-03 | 时间线至少 4 节点：SIGNAL / RISK_PASS / ORDER_FILLED / SL_SET |
| A-04 | 手动平仓 reason 为空时按钮 disabled |
| A-05 | 跨进程部署仍能从 Redis 读持仓 |

---

## 五、风险与合规大脑

> R1 爬到 80% 时有人知道。三个场景：看清距离 → 调参留痕 → 30s 应急。

**不负责**：执行风控计算、决定是否触发规则。

### 数据流

| 方向 | Key / 来源 | 用途 |
|------|-----------|------|
| 读 | `state:{node_id}:account` | R1/R5 计算 |
| 读 | `state:{node_id}:position:*` | R3/R6 计算 |
| 读 | `state:{node_id}:daily_pnl:*` | R4 计算 |
| 读 | `config:{node_id}:risk` | 阈值 |
| 读 | DecisionStore | 触发历史 |
| 写 | `config:{node_id}:risk` | 修改阈值 |
| 写 | `cmd:{node_id}` PAUSE/SHUTDOWN/CLOSE_POSITION | 紧急操作 |
| 写 | operation_audit | 审计 |

### API 契约

| 方法 | 路径 | 说明 | 状态 |
|------|------|------|------|
| GET | `/api/v1/risk/{exchange}?mode=` | 8 规则完整使用率 + 引擎状态 | 重写 |
| GET | `/api/v1/config/{exchange}?mode=` | 读取配置 | 加 mode + Redis 降级 |
| PUT | `/api/v1/config/{exchange}?mode=` | 批量更新 + 审计 | 加审计/reason |
| PUT | `/api/v1/config/{exchange}/{key}?mode=` | 单参数更新 + 审计 | 加审计 |
| GET | `/api/v1/risk/{exchange}/history?mode=&rule_id=` | 风控触发历史 | **新增** |
| POST | `/api/v1/risk/{exchange}/emergency?mode=` | 紧急操作聚合 | **新增** |

**R1-R8 使用率计算公式**：

| 规则 | 公式 | 实时可算 |
|------|------|---------|
| R1 | (`abs(daily_pnl)` / `balance`) / (`limit` / 100) × 100 | 是 |
| R2 | 最近 24h REDUCE/REJECT 占比（DecisionStore） | 非实时 |
| R3 | max(symbol_notional / balance) / limit × 100 | 是 |
| R4 | max(\|symbol_daily_pnl\| / balance) / limit × 100 | 是 |
| R5 | used_margin / balance / (limit/100) × 100 | 是 |
| R6 | max(long_total, short_total) / balance / limit × 100 | 是 |
| R7 | 当前杠杆 / 10 × 100（仅展示） | — |
| R8 | 距爆仓距离（依赖 liquidation_price，无则显示 N/A） | 有数据时 |

**紧急操作**：

| action | 执行 | 二次确认 |
|--------|------|---------|
| pause_all | PAUSE 到 cmd | 一次 |
| halt_node | SHUTDOWN 到 cmd | 一次 |
| pause_strategy | STOP_STRATEGY 到 cmd | 一次 |
| close_all | 遍历持仓 CLOSE_POSITION | **两次**（输入 CONFIRM） |

### 前端核心

| 组件 | 说明 |
|------|------|
| EmergencyBar | 始终可见，HALTED 时背景变红 |
| RuleGaugeGrid | 8 卡片，进度条颜色：<60%绿 / 60-80%黄 / 80-100%橙 / >100%红 |
| ConfigPanel | 表格行内编辑，Diff 弹窗确认，reason 必填 |
| TriggerHistoryPanel | 拦截记录表格，跳转决策实验室 |

### 验收标准

| 编号 | 条件 |
|------|------|
| A-01 | R1 使用率计算正确（-2% / -5% = 40%） |
| A-02 | 修改参数 Diff 弹窗正确，审计表记录 before/after |
| A-03 | 全部平仓需输入 CONFIRM |
| A-04 | ?rule_id=R1 聚焦 R1 卡片 + 触发历史预过滤 |
| A-05 | RuntimeConfig Redis key 改为 `config:{node_id}:risk` |

### HALTED 恢复流程（D-19）

```
HALTED ──次日 UTC 00:00──▶ 日亏损重置 → 自动解除 HALTED → RUNNING
HALTED ──手动提前恢复────▶ 用户点击「手动恢复」→ 确认弹窗(Tier 3) → RESUME 命令 → RUNNING
```

**Web 展示**：当节点处于 HALTED 状态时，EmergencyBar 显示：
- HALTED 原因（如 `R1 日亏损触发，当日亏损 -5.2%`）
- 预计自动恢复时间（`UTC 00:00，约 X 小时后`）
- 「手动提前恢复」按钮（二次确认弹窗，需输入 reason）
- 恢复前检查提示：建议用户在恢复前确认持仓风险 / 市场状态 / 是否调整阈值

**API**：

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/v1/risk/{exchange}/resume?mode=` | 手动提前恢复（Tier 3 确认 + reason 必填 + 审计） |

---

## 六、策略实验室

> 策略是信号的唯一来源。解决「哪些在跑、表现如何、怎么调参」。

**不负责**：策略逻辑计算、回测、脚本热加载。  
**边界约束（D-17）**：参数修改依赖 DYNAMIC_CONFIG 底层实现（I-08 RELOAD_STRATEGY_PARAMS 命令 + StrategyParamConfig），v1 先做只读视图。

### 数据流

| 方向 | Key / 来源 | 用途 |
|------|-----------|------|
| 读 | `state:{node_id}:strategies` | 策略注册表 |
| 读 | `config:strategy:{strategy_id}` | 策略参数 |
| 读 | DecisionStore | 信号统计 |
| 写 | `config:strategy:{strategy_id}` | 🔒 v2 参数修改 |
| 写 | `cmd:{node_id}` RELOAD_STRATEGY_PARAMS | 🔒 v2 |

### API 契约

| 方法 | 路径 | 说明 | v1 状态 |
|------|------|------|---------|
| GET | `/api/v1/strategy/{exchange}?mode=` | 策略列表 + 24h 统计 | ✅ |
| GET | `/api/v1/strategy/{exchange}/{strategy_id}` | 策略详情 + 7d 趋势 | ✅ |
| GET | `/api/v1/strategy/{exchange}/{strategy_id}/signals` | 信号历史 | ✅ |
| PUT | `/api/v1/strategy/{exchange}/{strategy_id}/params` | 修改参数 | 🔒 返回 503 |
| POST | `/api/v1/strategy/{exchange}/{strategy_id}/pause` | 暂停策略 | 🔒 返回 503 |
| GET | `/api/v1/strategy/{exchange}/{strategy_id}/audit` | 参数修改审计 | ✅ |

**DecisionStore 查询注意**：按策略过滤使用 `strategy_name` 列（策略类名），不是 `strategy_id`（注册 ID）。若需按注册 ID 查询，从 `state:{node_id}:strategies` 中取 `class_name` 再映射。

**响应 Schema**：

- `StrategyListOut`：node_id, strategies[StrategyOut], engine_paused
- `StrategyOut`：strategy_id, class_name, instruments, is_paused, params_current, params_defaults, params_changed, signals_24h, approved_24h, approval_rate

### 前端核心

| 组件 | 说明 |
|------|------|
| 策略卡片网格 | 运行状态、信号数、通过率、参数是否修改 |
| 详情 Drawer | Tab1 参数（v1 readonly）/ Tab2 绩效折线图 / Tab3 审计记录 |

### 验收标准

| 编号 | 条件 |
|------|------|
| AC-01 | 启动后 GET /strategy 返回注册策略，参数与 YAML 一致 |
| AC-02 | 策略卡片信号数 WebSocket 实时更新（降级：轮询） |
| AC-03 | 详情绩效 Tab 显示 7 天趋势 |
| AC-04 | 参数 Tab 所有输入框 readonly，保存按钮 disabled |

---

## 七、实时行情

> 数据延迟时的诊断工具。确认「是交易所问题还是自身连接问题」。

**不负责**：K 线计算、指标计算、交易操作。纯只读展示。

### 数据流

| 方向 | Key / 来源 | 用途 |
|------|-----------|------|
| 读 | `state:{node_id}:candle:{symbol}:{interval}` | 最新 OHLCV |
| 读 | `state:{node_id}:candle_ts:{symbol}:{interval}` | 数据新鲜度 |
| 读 | `state:{node_id}` | 连接状态（market_ws / private_ws） |

### API 契约

| 方法 | 路径 | 说明 | 状态 |
|------|------|------|------|
| GET | `/api/v1/market/{exchange}/candles?mode=&symbol=&interval=` | 最新 K 线数据 | **新增** |
| GET | `/api/v1/market/{exchange}/symbols?mode=` | 订阅中的品种列表 | **新增** |
| GET | `/api/v1/market/{exchange}/status?mode=` | 行情连接状态 + 各品种延迟 | **新增** |

**响应 Schema**：

- `MarketStatusOut`：node_id, market_ws_status, symbols[{symbol, interval, last_candle_ts_ms, stale_s, status}]
- `CandleOut`：symbol, interval, open, high, low, close, volume, open_time_ms, close_time_ms

### 前端核心

| 组件 | 说明 |
|------|------|
| SymbolSelector | 品种切换，显示各品种延迟状态 |
| CandleChart | ECharts K 线图（1m/5m/15m/1h 切换） |
| ConnectionStatusCard | market_ws / private_ws 连接状态指示 |
| StaleAlertBanner | 延迟 >30s 时显示红色告警 |

### 验收标准

| 编号 | 条件 |
|------|------|
| A-01 | ?symbol=BTCUSDT 直接展示该品种 K 线 |
| A-02 | K 线延迟 >5s 品种项标黄，>30s 标红 |
| A-03 | 连接断开时状态卡片变红 + 告警 Banner |
| A-04 | 从运维监控 data_stale 告警跳转后自动选中对应品种 |

---

## 八、AI 智能交易员

> 有三级权限、全链路工具访问、操作留痕的专业交易员参谋。

**不负责**：走旁路（所有写操作通过 cmd/config）、自由生成数字、执行策略逻辑。

### 三条执行路径

| 路径 | 触发 | 说明 |
|------|------|------|
| A 响应式 | 事件总线异常 → AIObserver（见下方触发条件） | 被动，5min 冷却 |
| B 巡检式 | 15min 定时器 → PatrolScheduler | 主动拉取全局状态 |
| C 对话式 | 用户 Chat → AIChat | 按需工具调用 |

三条路径共用 AIToolkit 和 PendingAction 状态机。

**路径 A — AIObserver 触发条件**：

| 条件 | 阈值 | 检测方式 |
|------|------|---------|
| 高拒绝率 | >80% 近 1h 信号被 DENIED | DecisionStore 轮询 |
| R1 重复触发 | ≥2 次/小时 | 监听 `pub:{node_id}:alert` type=risk_trigger |
| 系统告警 | ERROR 或 CRITICAL 级别 | 监听 `pub:{node_id}:alert` severity≥error |
| 系统 HALTED | 节点进入 HALTED 状态 | 监听 state 变化 |

5min 冷却期内同一条件不重复触发。

### 数据流

| 方向 | 来源 | 用途 |
|------|------|------|
| 读 | Redis state:* / config:* | 7 个读工具 |
| 读 | DecisionStore | 决策统计 |
| 写 | `cmd:{node_id}` / `config:*` | 4 个写工具（通过 PendingAction） |
| 写 | `pub:{node_id}:ai_suggestion` | 推送建议卡片 |
| 写 | audit log | AI 审计 |

### 工具目录

**读工具（无需审批）**：

| 工具 | 数据来源 |
|------|---------|
| get_positions(node_id) | Redis position:* |
| get_account(node_id) | Redis account |
| get_risk_status(node_id) | Redis state + config:risk |
| get_decision_stats(node_id, hours) | DecisionStore |
| get_recent_signals(node_id, n) | DecisionStore |
| get_bracket_status(node_id, position_id) | Redis bracket:* |
| get_node_health(node_id) | Redis heartbeat + candle_ts |

**写工具（生成 PendingAction → 建议卡片）**：

| 工具 | 写入路径 | Tier |
|------|---------|------|
| pause_strategy(node_id) | cmd PAUSE（⚠️ 暂停整个节点 SignalEngine，非单策略；单策略暂停需 STOP_STRATEGY） | 2 |
| close_position(node_id, symbol) | cmd CLOSE_POSITION | 3 |
| update_risk_param(node_id, rule_key, value) | config:risk | 3 |
| update_strategy_param(node_id, strategy_id, key, value) | config:strategy:* | 3 |

### PendingAction 状态机

```
PENDING ──用户采纳──▶ APPROVED ──执行──▶ EXECUTED
   │                                       
   ├──用户拒绝──▶ REJECTED
   │
   └──超时──▶ Tier2 生产: EXPIRED(降ALERT，不执行)
             Tier2 非生产: APPROVED(自动执行)
             Tier3: EXPIRED(不执行)
```

### API 契约

| 方法 | 路径 | 说明 | 状态 |
|------|------|------|------|
| GET | `/api/v1/ai/{exchange}/status` | AI 层状态 + 巡检信息 | 扩展 |
| GET | `/api/v1/ai/{exchange}/pending` | 待确认建议卡片 | 扩展 |
| POST | `/api/v1/ai/{exchange}/action/{id}/approve` | 采纳 | 扩展 |
| POST | `/api/v1/ai/{exchange}/action/{id}/reject` | 拒绝 | 扩展 |
| GET | `/api/v1/ai/{exchange}/audit` | 操作历史 | 扩展 |
| POST | `/api/v1/ai/{exchange}/chat` | 自然语言对话 | **新增** |
| GET | `/api/v1/ai/{exchange}/chat/history` | 对话历史 | **新增** |
| GET | `/api/v1/ai/{exchange}/patrol/latest` | 最近巡检快照 | **新增** |

### 前端核心

| 组件 | 说明 |
|------|------|
| SuggestionBar | 全局顶部，有建议时展开，含 Tier 标签/倒计时/采纳/忽略 |
| AIChatPanel | 右下角浮窗（D-15），占右侧 1/3 宽度，10 轮上下文 |
| AI 操作历史页 | `/ai/history`，所有 PendingAction 记录 |

### 验收标准

| 编号 | 条件 |
|------|------|
| AC-01 | 拒绝率 >80% → 建议卡片展示，含具体数值和工具来源 |
| AC-02 | 生产 Tier2 超时 → EXPIRED，不自动执行 |
| AC-03 | 用户问「R2 触发多少次」→ 回答含具体数字 + data_sources |
| AC-04 | 巡检 15min 自动执行，结果写 audit log |
| AC-05 | 采纳 Tier3 → 二次确认弹窗 → cmd 写入 → audit 记录 actor_type=ai |

---

## 九、横切能力：操作审计

贯穿所有模块，不是独立页面。

**写入端**：WebAPI AuditMiddleware 自动拦截所有写操作（POST/PUT/DELETE），config 和 cmd 路由在 handler 层补充 before/after。

**查询端**：`GET /api/v1/audit?node_id=&actor_type=&event_type=&start_ms=&end_ms=&limit=`

**AI 与人类共用同一张表**，`actor_type` 区分（user / ai / system）。

---

## 十、实施优先级

### P0：基础设施（所有模块前提）

| 编号 | 任务 | 决策 |
|------|------|------|
| I-01 | Node ID 改为 `{exchange}_{mode}` | D-04 |
| I-02 | 统一告警 schema，所有发 alert 处遵守 | D-09 |
| I-03 | WebAPI lifespan 启动 Redis→WS 桥接任务 | D-08 |
| I-04 | DataEngine 写 candle_ts，超阈值发 alert | D-11 |
| I-05 | 操作审计中间件 | D-10 |

### P1：底层数据补全

| 编号 | 任务 | 决策 |
|------|------|------|
| I-06 | ProtectionEngine 写 bracket 到 Redis | D-07 |
| I-07 | close_reason 各平仓来源写入 | D-18 |
| I-08 | CommandHandler 新增 CLOSE_POSITION / STOP_STRATEGY / RELOAD_STRATEGY_PARAMS | — |
| I-09 | RuntimeConfig Redis key 迁移到 `config:{node_id}:risk` | — |

### P2：Web 业务模块

| 编号 | 任务 | 依赖 |
|------|------|------|
| I-10 | 运维监控中枢 | I-01~05 |
| I-11 | 决策信号实验室 | I-01 |
| I-12 | 仓位生命周期 | I-06, I-07, I-08 |
| I-13 | 风险合规大脑 | I-02, I-09 |
| I-14 | 实时行情 | I-01, I-04 |

### P3：增强功能

| 编号 | 任务 | 依赖 |
|------|------|------|
| I-15 | 策略实验室（只读视图） | I-01 |
| I-16 | AI 工具层 + 建议卡片 | I-05, I-10~13 |
| I-17 | AI 聊天 + 巡检 | I-16 |
| I-18 | 跨模块 URL 跳转 | I-10~14 |
| I-19 | 回测 Web 集成（独立子模块） | I-01 |

### 待定

| 编号 | 任务 | 状态 |
|------|------|------|
| D-20 | 挂单超时展示告警 + 自动取消逻辑 | 🔜 依赖交易所订单类型，列入后续迭代 |
