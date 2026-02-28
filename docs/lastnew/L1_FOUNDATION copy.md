# L1：基础规则与数据契约

> **版本**: 2.0  
> **日期**: 2026-02-25  
> **状态**: 权威源  
> **约束**: 所有模块设计、代码实现中涉及的命名、Key、Schema、路径，以本文档为唯一来源。不得在其他文档中重复定义。

---

## 一、Node ID

```
node_id = "{exchange}_{mode}"
```

| 示例 | 说明 |
|------|------|
| `binance_live` | Binance 生产节点 |
| `binance_paper` | Binance 模拟节点 |
| `okx_live` | OKX 生产节点 |
| `backtest_{date}_{run_id[:4]}` | 回测节点 |

解析规则：

```python
def parse_node_id(node_id: str) -> tuple[str, str]:
    """返回 (exchange, mode)"""
    if node_id.startswith("backtest_"):
        return "backtest", "backtest"
    exchange, mode = node_id.split("_", 1)
    return exchange, mode
```

回测节点特殊：`backtest_` 前缀的 node_id 不显示在运维监控页，exchange 固定为 `"backtest"`。

---

## 二、Redis Key 字典

> 所有 `{node_id}` 遵循第一节格式。本节是 Redis key 的 **唯一权威定义**。

### 2.1 状态键（写：TradingNode → 读：WebAPI）

| Key | 类型 | 频率 | TTL | 用途 |
|-----|------|------|-----|------|
| `state:{node_id}` | HASH | 10s | — | 节点心跳与连接状态 |
| `state:{node_id}:account` | HASH | 每次更新 | — | 账户余额与资金 |
| `state:{node_id}:position:{strategy_id}:{instrument_id}` | HASH | 持仓变化 | — | 单个持仓 |
| `state:{node_id}:order:{client_order_id}` | HASH | 订单变化 | 24h(终态) | 单个订单 |
| `state:{node_id}:orders` | HASH | 活跃订单变化 | — | 活跃订单索引 |
| `state:{node_id}:candle:{symbol}:{interval}` | HASH | K线完成 | — | 最新 OHLCV |
| `state:{node_id}:candle_ts:{symbol}:{interval}` | STRING | K线完成 | — | K线 close_time_ms（数据新鲜度） |
| `state:{node_id}:bracket:{position_id}` | HASH | 价变>0.1%或5s | — | TP/SL 实时状态 |
| `state:{node_id}:strategies` | STRING(JSON) | 注册/注销时 | — | 策略注册表快照 |
| `state:{node_id}:daily_pnl:{symbol}` | STRING | 每次成交 | — | 单品种当日已实现盈亏 |

#### `state:{node_id}` 字段

| 字段 | 类型 | 说明 |
|------|------|------|
| heartbeat | INT | 毫秒时间戳 |
| state | STRING | STARTING / RUNNING / DEGRADED / STOPPING / STOPPED / FAILED |
| mode | STRING | live / paper |
| exchange | STRING | binance / okx / bybit |
| market_ws | STRING | connected / disconnected / unknown |
| private_ws | STRING | connected / disconnected / unknown |
| redis_conn | STRING | connected / disconnected / unknown |
| start_time_ms | INT | 启动时间戳 |

#### `state:{node_id}:account` 字段

| 字段 | 类型 | 说明 |
|------|------|------|
| balance | STRING(Decimal) | 账户总余额 |
| used_margin | STRING(Decimal) | 已用保证金 |
| daily_pnl | STRING(Decimal) | 当日总已实现盈亏 |
| equity | STRING(Decimal) | 净资产 |

#### `state:{node_id}:position:*` 字段

| 字段 | 类型 | 说明 |
|------|------|------|
| position_id | STRING | Position UUID（bracket key 索引） |
| instrument_id | STRING | BTCUSDT |
| strategy_id | STRING | ma_cross |
| side | STRING | LONG / SHORT |
| quantity | STRING(Decimal) | 数量 |
| avg_entry_price | STRING(Decimal) | 均价 |
| realized_pnl | STRING(Decimal) | 已实现盈亏 |
| is_closed | STRING | True / False |
| signal_id | STRING | 触发信号 trace_id（开仓时写入） |
| opened_at_ms | STRING | 开仓时间戳 |

#### `state:{node_id}:bracket:{position_id}` 字段

| 字段 | 类型 | 说明 |
|------|------|------|
| tp_price | STRING(Decimal) | 止盈价，无则空 |
| sl_price | STRING(Decimal) | 止损价 |
| tp_order_id | STRING | 止盈订单 ID |
| sl_order_id | STRING | 止损订单 ID |
| tp_status | STRING | PENDING / ACTIVE / TRIGGERED / CANCELLED / NONE |
| sl_status | STRING | PENDING / ACTIVE / TRIGGERED / CANCELLED / NONE |
| current_distance_tp_pct | STRING | 当前价距 TP 百分比 |
| current_distance_sl_pct | STRING | 当前价距 SL 百分比 |
| triggered_order | STRING | TP / SL / NONE |
| close_reason | STRING | TP / SL / R1_halt / R5_margin / manual / NONE |
| updated_at_ms | INT | 更新时间戳 |

### 2.2 命令键（写：WebAPI → 消费：TradingNode）

| Key | 类型 | TTL | 用途 |
|-----|------|-----|------|
| `cmd:{node_id}` | LIST | — | 命令队列（RPUSH/BLPOP） |
| `cmd_result:{cmd_id}` | STRING | 60s | 命令执行结果 |

### 2.3 配置键（写：WebAPI → 读：TradingNode 热加载）

| Key | 类型 | 用途 |
|-----|------|------|
| `config:{node_id}:risk` | HASH | R1-R6 风控阈值 |
| `config:strategy:{strategy_id}` | HASH | 策略运行时参数 |
| `config:{node_id}:trading` | HASH | 交易开关 |

#### `config:{node_id}:risk` 字段（与 RuntimeConfig.DEFAULTS 一致）

| 字段 | 默认值 | 规则 | 合法范围 |
|------|--------|------|---------|
| max_daily_loss_pct | 5.0 | R1 日亏损 | 0.0 ~ 50.0 |
| single_risk_pct | 2.0 | R2 单笔风险 | 0.0 ~ 20.0 |
| max_symbol_position_pct | 30.0 | R3 品种仓位 | 0.0 ~ 100.0 |
| symbol_daily_loss_pct | 3.0 | R4 品种日亏 | 0.0 ~ 30.0 |
| max_margin_utilization | 80.0 | R5 保证金 | 0.0 ~ 100.0 |
| same_dir_exposure_pct | 50.0 | R6 同向敞口 | 0.0 ~ 100.0 |

变更通知：`PUBLISH config_change "{node_id}:{config_key}"`

### 2.4 事件频道（Pub/Sub）

| 频道 | 发布方 | 状态 |
|------|--------|------|
| `pub:{node_id}:order` | TradingNode | **待确认**（StateManager.publish_event 已定义，无调用方） |
| `pub:{node_id}:trade` | TradingNode | **待确认**（同上） |
| `pub:{node_id}:signal` | TradingNode | **待实现**（降级：WebAPI 轮询 DecisionStore） |
| `pub:{node_id}:alert` | TradingNode | 需标准化 |
| `pub:{node_id}:ai_suggestion` | WebAPI AI 层 | 新增 |
| `pub:{node_id}:position` | TradingNode | **待实现**（降级：WebSocket 2s snapshot） |

---

## 三、命令类型

所有 `cmd:{node_id}` 队列中的消息遵循统一格式：

```json
{
  "cmd_id": "uuid4",
  "type": "<见下表>",
  "payload": {},
  "timestamp": "ISO-8601",
  "actor_type": "user | ai | system",
  "request_id": "uuid4"
}
```

| type | payload | 说明 | CommandHandler 状态 |
|------|---------|------|-------------------|
| SHUTDOWN | — | 关闭节点 | 已实现 |
| RESTART | — | 重启节点 | 已实现 |
| PAUSE | — | 暂停信号引擎（整节点） | 已实现 |
| RESUME | — | 恢复信号引擎 | 已实现 |
| PING | `{request_id}` | 心跳检测 | 已实现 |
| CLOSE_POSITION | `{symbol, strategy_id, reason}` | 市价平仓 | **待实现** |
| STOP_STRATEGY | `{strategy_id, reason}` | 停止指定策略 | **待实现** |
| RELOAD_STRATEGY_PARAMS | `{strategy_id}` | 重载策略参数 | **待实现** |

---

## 四、API 路径规范

### 4.1 前缀约定

所有业务 API 路径使用 `/api/v1/` 前缀 + 模块名：

| 模块 | 路径前缀 | 路由文件 |
|------|---------|---------|
| 节点管理 | `/api/v1/nodes/` | `routes/nodes.py` |
| 告警 | `/api/v1/alerts/` | `routes/alerts.py` |
| 系统资源 | `/api/v1/system/` | `routes/system.py` |
| 决策实验室 | `/api/v1/decisions/` | `routes/decisions.py` |
| 仓位管理 | `/api/v1/positions/` | `routes/positions.py` |
| 风控 | `/api/v1/risk/` | `routes/risk.py` |
| 风控配置 | `/api/v1/config/` | `routes/config.py` |
| 策略实验室 | `/api/v1/strategy/` | `routes/strategy.py` |
| 实时行情 | `/api/v1/market/` | `routes/market.py` |
| AI 交易员 | `/api/v1/ai/` | `routes/ai.py` |
| 回测 | `/api/v1/backtest/` | `routes/backtest.py` |
| 操作审计 | `/api/v1/audit/` | `routes/audit.py` |

### 4.2 节点参数约定

所有节点相关路由使用 `{exchange}` 路径参数 + 可选 `?mode=` 查询参数：

```
GET /api/v1/risk/{exchange}?mode=live
```

内部解析：`node_id = f"{exchange}_{mode}"`，`mode` 默认 `"live"`。

**跨节点聚合查询**：部分接口需聚合所有节点数据（如全局持仓列表），此时 `exchange` 和 `mode` 作为可选 query params：

```
GET /api/v1/positions?exchange=binance&mode=live   # 按条件过滤
GET /api/v1/positions                               # 返回所有节点
```

### 4.3 特殊路径

| 路径 | 用途 |
|------|------|
| `/ws` | WebSocket 连接端点 |
| `/health` | 健康检查（不审计） |
| `/admin/*` | 前端静态文件（不审计） |

---

## 五、WebSocket 协议

### 5.1 连接

- 端点：`ws://{host}/ws`
- 认证：连接后首条消息发送 `{"type": "auth", "api_key": "<key>"}`，服务端回 `{"type": "auth_ok"}` 或 `{"type": "auth_error", "message": "..."}`（认证失败断开连接）
- 心跳：客户端每 30s 发 `{"type": "ping"}`，服务端回 `{"type": "pong"}`

### 5.2 消息信封

```json
{ "type": "snapshot | event", "ts": 1740481920000 }
```

### 5.3 Snapshot（每 2s）

```json
{
  "type": "snapshot",
  "ts": 1740481920000,
  "data": {
    "nodes": [NodeStatusPayload],
    "positions": [PositionSummaryPayload],
    "portfolio": PortfolioPayload,
    "pending_alerts_count": 3,
    "pending_ai_suggestions_count": 1
  }
}
```

### 5.4 Event（事件驱动）

```json
{
  "type": "event",
  "event_type": "<见下表>",
  "ts": 1740481920000,
  "node_id": "binance_live",
  "data": {}
}
```

| event_type | 触发源 | 状态 |
|------------|--------|------|
| alert | `pub:{node_id}:alert` | 需实现桥接 |
| node_state_change | 节点状态变化 | 需实现桥接 |
| order_event | `pub:{node_id}:order` | 需实现桥接 |
| ai_suggestion | `pub:{node_id}:ai_suggestion` | 新增 |
| bracket_triggered | TP/SL 触发 | 新增 |
| risk_halted | R1 熔断 | 新增 |
| signal | `pub:{node_id}:signal` | **待实现** |
| position_update | `pub:{node_id}:position` | **待实现** |

---

## 六、数据库 Schema

### 6.1 DecisionStore（SQLite，实际表结构）

> 以下为代码中 `_ensure_tables()` 的实际列名，所有 SQL 查询必须使用这些列名。

**signal_traces**

| 列名 | 类型 | 约束 |
|------|------|------|
| id | INTEGER | PRIMARY KEY AUTOINCREMENT |
| trace_id | TEXT | UNIQUE NOT NULL |
| timestamp_ms | INTEGER | NOT NULL |
| source | TEXT | NOT NULL |
| strategy_name | TEXT | NOT NULL |
| symbol | TEXT | NOT NULL |
| direction | TEXT | NOT NULL |
| market_snapshot | TEXT | NOT NULL (JSON) |
| decision_conditions | TEXT | JSON |
| strategy_params | TEXT | JSON |
| reason_text | TEXT | |
| node_id | TEXT | NOT NULL DEFAULT 'unknown'（迁移新增） |

**risk_check_traces**

| 列名 | 类型 | 约束 |
|------|------|------|
| id | INTEGER | PRIMARY KEY AUTOINCREMENT |
| trace_id | TEXT | NOT NULL, FK → signal_traces.trace_id |
| final_decision | TEXT | NOT NULL（APPROVED / DENIED / REDUCED） |
| final_quantity | TEXT | NOT NULL |
| original_quantity | TEXT | NOT NULL |
| rule_checks | TEXT | NOT NULL (JSON) |
| reject_reason | TEXT | |
| triggered_rules | TEXT | JSON array |
| risk_snapshot | TEXT | JSON |
| suggestions | TEXT | JSON |
| check_start_ms | INTEGER | NOT NULL |
| check_end_ms | INTEGER | NOT NULL |
| node_id | TEXT | NOT NULL DEFAULT 'unknown'（迁移新增） |

**order_intents**

| 列名 | 类型 | 约束 |
|------|------|------|
| id | INTEGER | PRIMARY KEY AUTOINCREMENT |
| intent_id | TEXT | UNIQUE NOT NULL |
| signal_id | TEXT | NOT NULL, FK → signal_traces.trace_id |
| trace_id | TEXT | |
| exchange | TEXT | NOT NULL |
| symbol | TEXT | NOT NULL |
| direction | TEXT | NOT NULL |
| action | TEXT | NOT NULL |
| requested_qty | TEXT | NOT NULL |
| approved_qty | TEXT | NOT NULL |
| filled_qty | TEXT | DEFAULT '0' |
| entry_price | TEXT | |
| stop_loss | TEXT | |
| take_profit | TEXT | |
| status | TEXT | NOT NULL |
| status_history | TEXT | JSON |
| parent_order_id | TEXT | |
| tp_order_id | TEXT | |
| sl_order_id | TEXT | |
| created_at_ms | INTEGER | NOT NULL |
| updated_at_ms | INTEGER | NOT NULL |
| node_id | TEXT | NOT NULL DEFAULT 'unknown'（迁移新增） |

**映射注意**：
- `signal_traces.strategy_name` 存策略类名（如 `MACrossStrategy`）
- `SignalEngine` 注册时的 `strategy_id`（如 `macrossstrategy_BTCUSDT`）与 `strategy_name` 不同
- 查询时需明确使用哪个：按策略类名过滤用 `strategy_name`，按注册 ID 查则需建立映射

### 6.2 operation_audit（SQLite，新建）

| 列名 | 类型 | 说明 |
|------|------|------|
| id | INTEGER | PRIMARY KEY |
| ts_ms | INTEGER | 毫秒时间戳 |
| ts_iso | TEXT | ISO-8601 |
| event_type | TEXT | config_update / cmd_dispatch / position_close / ... |
| actor_type | TEXT | user / ai / system |
| actor_id | TEXT | session_id / ai_action_id |
| node_id | TEXT | |
| operation | TEXT | 操作描述 |
| target | TEXT | Redis key 或资源路径 |
| before_value | TEXT | JSON |
| after_value | TEXT | JSON |
| reason | TEXT | |
| request_id | TEXT | |

### 6.3 alert_history（SQLite，新建）

| 列名 | 类型 | 说明 |
|------|------|------|
| alert_id | TEXT | PRIMARY KEY |
| ts_ms | INTEGER | |
| ts_iso | TEXT | |
| node_id | TEXT | |
| type | TEXT | 见第七节告警类型枚举 |
| severity | TEXT | warning / error / critical |
| message | TEXT | |
| context | TEXT | JSON |
| suggested_action | TEXT | |
| status | TEXT | new / acked / dismissed |

### 6.4 chat_history（SQLite，新建）

| 列名 | 类型 | 说明 |
|------|------|------|
| id | INTEGER | PRIMARY KEY |
| session_id | TEXT | |
| node_id | TEXT | |
| ts_ms | INTEGER | |
| role | TEXT | user / assistant |
| content | TEXT | |
| tool_calls | TEXT | JSON |
| suggestion_id | TEXT | 关联 PendingAction.action_id |

---

## 七、数据契约

### 7.1 Alert Payload

```json
{
  "alert_id": "uuid",
  "ts": 1740481920000,
  "ts_iso": "2026-02-25T14:32:00Z",
  "node_id": "binance_live",
  "type": "<alert_type>",
  "severity": "warning | error | critical",
  "message": "人类可读描述",
  "context": {},
  "suggested_action": "建议操作"
}
```

| alert_type | severity | context 字段 |
|------------|---------|-------------|
| data_stale | warning/error | symbol, interval, stale_s, last_candle_ts_ms |
| risk_trigger | warning/error | rule_id, rule_name, current_value, threshold, decision |
| node_degraded | warning | state, reason, connections |
| node_halted | critical | reason, triggered_rule |
| order_failed | error | order_id, symbol, side, qty, reason |
| bracket_triggered | warning | parent_order_id, symbol, trigger_type, trigger_price, close_reason |
| connection_lost | error | connection_type, exchange, reconnect_attempt |

### 7.2 操作审计记录

所有写操作（人类 + AI）统一格式，`actor_type` 区分：

| event_type | 触发场景 |
|------------|---------|
| config_update | 修改 config:* |
| cmd_dispatch | 发送 cmd:{node_id} |
| position_close | 手动平仓 |
| strategy_toggle | 启停策略 |
| ai_action_approved | 采纳 AI 建议 |
| ai_action_rejected | 拒绝 AI 建议 |
| risk_param_change | 修改风控阈值 |

### 7.3 PendingAction（AI 建议卡片）

| 字段 | 类型 | 说明 |
|------|------|------|
| action_id | str | UUID |
| tier | int | 1 / 2 / 3 |
| action_type | str | PAUSE_STRATEGY / CLOSE_POSITION / UPDATE_RISK_PARAM / ... |
| reasoning | str | AI 推理过程（必须引用工具数据） |
| data_sources | list | `[{"tool": str, "ts": int, "params"?: dict}]` |
| params | dict | 操作参数 |
| status | str | PENDING / APPROVED / REJECTED / EXECUTED / EXPIRED |
| source | str | anomaly / patrol / chat |
| node_id | str | |
| mode | str | live / paper |
| created_at | int | ms |
| expires_at | int | ms |

### 7.4 data_sources 格式（统一）

所有涉及「数据来源」的字段使用对象数组：

```json
[{ "tool": "get_risk_status", "ts": 1740481921000, "params": {"hours": 24} }]
```

---

## 八、安全与隔离规则

### 8.1 操作路径

| 规则 | 说明 | 决策编号 |
|------|------|---------|
| AI 与人类同路径 | AI 写操作只走 `cmd:{node_id}` 和 `config:*`，无旁路 | D-01 |
| 所有写操作必须审计 | WebAPI 中间件拦截 POST/PUT/DELETE，记录审计 | D-10 |
| AI 数值来源 | AI 回答中所有数值必须来自工具调用，不来自 LLM | D-14 |

### 8.2 AI 权限分级

| Tier | 触发条件 | 生产超时 | 模拟超时 | 决策编号 |
|------|---------|---------|---------|---------|
| 1 | 告警/日志（无状态副作用） | 自动执行 | 自动执行 | — |
| 2 | PAUSE 等中风险 | 超时降 ALERT，不执行 | 5min 自动批准 | D-12 |
| 3 | 平仓/改参数等高风险 | 30min 过期，不执行 | 同生产 | — |

### 8.3 模式隔离

| 规则 | 实现方式 | 决策编号 |
|------|---------|---------|
| Redis key 隔离 | node_id 含 mode，key 自动隔离 | D-04 |
| DecisionStore 隔离 | node_id 列过滤 | D-06 |
| 回测隔离 | BacktestEngine 独立进程，不写 Redis | — |

### 8.4 数据新鲜度阈值

| 延迟 | 状态 | 动作 |
|------|------|------|
| < 5s | ok | — |
| 5-30s | warning | WebSocket snapshot 携带 |
| > 30s | stale | 发布 alert（type=data_stale, severity=error） |

---

## 九、close_reason 枚举

所有平仓原因使用统一枚举值：

| close_reason | 写入方 | 触发场景 |
|-------------|--------|---------|
| TP | ProtectionEngine | 止盈订单成交 |
| SL | ProtectionEngine | 止损订单成交 |
| R1_halt | RiskEngine | 日亏损强平 |
| R5_margin | RiskEngine | 保证金不足强平 |
| manual | CommandHandler | 手动平仓命令 |

---

## 十、决策编号索引

完整决策列表见 `WEB_PLATFORM_DISCUSSION.md` 最终共识章节（D-01 ~ D-21）。

本文档涉及的关键决策：D-01（同路径）、D-04（Node ID）、D-06（DecisionStore）、D-07（Bracket 写 Redis）、D-08（Redis 桥接）、D-09（告警 Schema）、D-10（操作审计）、D-11（数据新鲜度）、D-12（Tier2 生产超时）、D-14（数值来源）、D-18（close_reason）。
