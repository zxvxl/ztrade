# MODULE_IMPLEMENTATION_PLAN -- 分阶段实施路线图

**版本**: 1.0
**日期**: 2026-02-27
**团队**: backend-architect, trading-expert, frontend-architect, qa-expert
**总预估**: 后端 30-40h + 前端 16-20h

---

## 1. 实施概览

```
Phase 0 (基础)      Phase 1 (引擎)       Phase 2 (集成)       Phase 3 (前端)
┌────────────┐     ┌────────────────┐    ┌────────────────┐   ┌────────────┐
│ M01 基础设施 │────▶│ M02 DataEngine │───▶│ M07 DecisionSt │   │ M10 前端    │
│ 3-4h       │     │ M03 SignalEng  │   │ M08 CommandHdlr│   │ 16-20h     │
│ [无依赖]   │     │ M04 RiskEngine │   │ M09 WebAPI     │   │ [M09完成后] │
│            │     │ M05 ExecEngine │   │ 集成测试        │   │            │
│            │     │ M06 ProtectEng │   │ 12-16h         │   │            │
│            │     │ 15-20h (并行)  │   │                │   │            │
└────────────┘     └────────────────┘   └────────────────┘   └────────────┘
    Day 1               Day 2-4              Day 5-7           Day 8-12
```

**关键路径**: M01 → M02 → M03 → M04 → M05 → M06 (串行依赖链)
**并行窗口**: M03/M04 可并行 | M07/M08 可并行 | M09 部分可与 Phase 1 并行 | M10 完全独立

---

## 2. 完整文件变更清单 (去重合并)

### 2.1 新建文件 (14 个)

| # | 文件路径 | 来源模块 | 说明 |
|---|---------|---------|------|
| 1 | `ztrade/core/enums.py` | M01 | 统一枚举入口 (12 个枚举) |
| 2 | `ztrade/core/constants.py` | M01 | 全局常量 |
| 3 | `ztrade/core/node_id.py` | M01 | node_id 生成/解析 |
| 4 | `ztrade/risk/rules/r9_strategy_exposure.py` | M04 | R9 策略级持仓上限规则 |
| 5 | `ztrade/infra/audit_logger.py` | M08 | JSONL 审计日志写入器 |
| 6 | `ztrade/webapi/response.py` | M09 | 统一响应包装 ok/ok_list/err |
| 7 | `ztrade/webapi/alert_bridge.py` | M09 | Redis→WS 告警桥接 |
| 8 | `ztrade/webapi/routes/alerts.py` | M09 | 告警 API (3 端点) |
| 9 | `ztrade/webapi/routes/strategy.py` | M09 | 策略 API (4 端点) |
| 10 | `ztrade/webapi/routes/market.py` | M09 | 行情 API (3 端点) |
| 11 | `ztrade/webapi/routes/audit.py` | M09 | 审计查询 API (1 端点) |
| 12 | `tests/unit/test_data_engine.py` | M02 | DataEngine 单元测试 |
| 13 | `tests/unit/test_command_handler_m08.py` | M08 | CommandHandler 增强测试 |
| 14 | `tests/integration/test_concurrent_rw.py` | M07 | DecisionStore 并发测试 |

### 2.2 修改文件 (23 个, 按修改频率排序)

| # | 文件路径 | 涉及模块 | 主要改动 |
|---|---------|---------|---------|
| **1** | `ztrade/trading_node/node.py` | **M01+M02+M04+M05+M08** | node_id 字段; 所有 Engine 构造参数; _register_commands 新增 2 命令; 新增 2 handler |
| **2** | `ztrade/infra/cache.py` | **M01+M05** | CacheKey 全部方法 node_id 化; Cache.__init__ exchange→node_id; Order 序列化检查 |
| **3** | `ztrade/infra/command_handler.py` | **M01+M05+M08** | exchange→node_id; CacheKey; 审计; PONG 增强; 2 新命令常量 |
| **4** | `ztrade/risk/risk_engine.py` | **M04** | node_id; R9 集成; AlertPublisher; get_daily_stats; get_rule_usage_pct; _halted_since_ms |
| **5** | `ztrade/signal/signal_engine.py` | **M03** | FilterChain 增强; node_id+decision_store; _in_risk_callback; _write_signal_trace; get_strategies; stop_strategy |
| **6** | `ztrade/execution/execution_engine.py` | **M05** | node_id+decision_store; close_position(); intent 记录 |
| **7** | `ztrade/risk/protection_engine.py` | **M06** | node_id+redis+decision_store; Redis bracket sync; 距离更新; TP 取消; Layer 2 监控 |
| **8** | `ztrade/infra/decision_store.py` | **M07** | __init__ 增强(timeout/mmap); _migrate_node_id; alert_history 表; save 方法 node_id; export/backup/cleanup |
| **9** | `ztrade/infra/runtime_config.py` | **M01** | exchange→node_id; key 格式; 旧 key 迁移 |
| **10** | `ztrade/infra/state_manager.py` | **M01** | 所有方法 exchange→node_id; delete_bracket() |
| **11** | `ztrade/data/data_engine.py` | **M02** | node_id+redis_client; _sync_candle_to_redis(); get_latest_candle_ts() |
| **12** | `ztrade/risk/risk_tracing.py` | **M04** | node_id 传播到 save_*_trace |
| **13** | `ztrade/risk/rules/__init__.py` | **M04** | 导出 R9StrategyExposure |
| **14** | `ztrade/risk/rules/base.py` | **M04** | RiskContext 新增 strategy_id 字段 |
| **15** | `ztrade/core/entities/order.py` | **M05** | 新增 Order.to_dict() 方法 |
| **16** | `ztrade/webapi/deps.py` | **M01+M09** | registry node_id; get_node_or_404 mode; send_redis_command CacheKey |
| **17** | `ztrade/webapi/schemas.py` | **M08+M09** | CommandRequest payload/reason/actor; NodeStatus/PositionOut/RiskStatus 扩展 |
| **18** | `ztrade/webapi/routes/nodes.py` | **M09** | mode 参数; 允许 7 种命令; 响应包装 |
| **19** | `ztrade/webapi/routes/positions.py` | **M09** | mode 参数; bracket 字段; signal_id |
| **20** | `ztrade/webapi/routes/risk.py` | **M09** | mode 参数; R1-R8 usage_pct; emergency/resume |
| **21** | `ztrade/webapi/routes/decisions.py` | **M09** | node_id 过滤; timeline/by-strategy 端点 |
| **22** | `ztrade/webapi/routes/ws.py` | **M09** | 快照增强 (node_id, bracket, risk_state) |
| **23** | `ztrade/webapi/app.py` | **M09** | 注册新路由; 异常处理器; AlertBridge 生命周期 |

### 2.3 热力图: 哪些文件被多个模块修改

```
文件                               M01  M02  M03  M04  M05  M06  M07  M08  M09
─────────────────────────────────────────────────────────────────────────────────
trading_node/node.py                ●         ●    ●    ●              ●
infra/cache.py                      ●                   ●
infra/command_handler.py            ●                   ●              ●
webapi/deps.py                      ●                                       ●
webapi/schemas.py                                                      ●    ●

● = 该模块修改此文件
```

**冲突风险**: `node.py` 被 5 个模块修改 -- 需要严格的合并顺序或统一一次性改动。

---

## 3. 分阶段实施计划

### Phase 0: 基础设施层 (M01) -- Day 1

**前置条件**: 无
**估时**: 3-4h
**执行者**: backend-architect (独占)

| 步骤 | 文件 | 操作 | 预估 |
|------|------|------|------|
| 0.1 | `ztrade/core/enums.py` | 新建 | 0.5h |
| 0.2 | `ztrade/core/constants.py` | 新建 | 0.3h |
| 0.3 | `ztrade/core/node_id.py` | 新建 | 0.5h |
| 0.4 | `ztrade/infra/cache.py` | 修改 CacheKey | 1h |
| 0.5 | `ztrade/infra/runtime_config.py` | 修改 key + 迁移 | 0.5h |
| 0.6 | `ztrade/infra/state_manager.py` | 修改 exchange→node_id | 0.5h |
| 0.7 | `ztrade/webapi/deps.py` | 修改 registry | 0.3h |
| 0.8 | `ztrade/trading_node/node.py` | 修改 self._node_id | 0.5h |
| 0.9 | 运行全部已有测试 | `pytest tests/` | 验证不破坏 |

**完成标志**: `pytest tests/unit/test_cache.py tests/unit/test_runtime_config.py tests/unit/test_trading_node.py` 全绿

**Phase 0 gate**: M01 验证清单 9 项全通过

---

### Phase 1: 引擎层 (M02-M06) -- Day 2-4

**前置条件**: Phase 0 完成 (node_id, CacheKey 可用)
**估时**: 15-20h (3 人并行)

#### 并行分组

```
                   Phase 0 完成
                       │
          ┌────────────┼────────────┐
          ▼            ▼            ▼
    backend-arch   trading-exp   qa-expert
    ┌──────────┐  ┌──────────┐  ┌──────────┐
    │ M02 Data │  │ M03 Signal│  │ M07 Deci │
    │  4-6h    │  │  2-3h    │  │  3-4h    │
    └────┬─────┘  └────┬─────┘  └──────────┘
         │             │
         │        ┌────┴─────┐
         │        │ M04 Risk │
         │        │  4-6h    │
         │        └────┬─────┘
         │             │
    ┌────┴─────────────┴─────┐
    │ M05 ExecutionEngine     │
    │  5-7h (backend-arch)    │
    └────────────┬────────────┘
                 │
    ┌────────────┴────────────┐
    │ M06 ProtectionEngine    │
    │  3-4h (trading-expert)  │
    └─────────────────────────┘
```

#### Day 2: 并行开工

| 执行者 | 模块 | 文件 | 预估 |
|--------|------|------|------|
| backend-architect | **M02** | `data_engine.py`, `node.py` | 4-6h |
| trading-expert | **M03** | `signal_engine.py` | 2-3h |
| qa-expert | **M07** | `decision_store.py` | 3-4h |

**M02 改动**:
- `data_engine.py`: 新增 `_sync_candle_to_redis()`, `get_latest_candle_ts()`, 构造函数加 node_id/redis_client
- `node.py`: DataEngine 构造参数更新
- 新建 `tests/unit/test_data_engine.py`

**M03 改动**:
- `signal_engine.py`: FilterChain 增强 (R0-b2/R0-c/R0-d); node_id+decision_store; _write_signal_trace; stop_strategy(); get_strategies()

**M07 改动**:
- `decision_store.py`: __init__ 增强; _migrate_node_id(); alert_history 表; save 方法 node_id; export/backup/cleanup

#### Day 3: M04 + M05 开工

| 执行者 | 模块 | 前置 | 文件 | 预估 |
|--------|------|------|------|------|
| trading-expert | **M04** | M03 完成 | `risk_engine.py`, `risk_tracing.py`, `rules/base.py`, 新建 `r9_strategy_exposure.py` | 4-6h |
| backend-architect | **M05** | M02 完成 | `execution_engine.py`, `order.py`, `node.py`, `command_handler.py` | 5-7h |

**M04 改动**:
- `risk_engine.py`: node_id; R9 集成到 Phase 1; AlertPublisher; get_daily_stats/get_rule_usage_pct; _halted_since_ms
- `risk_tracing.py`: node_id 传播
- `rules/base.py`: RiskContext 新增 strategy_id
- 新建 `rules/r9_strategy_exposure.py`

**M05 改动**:
- `execution_engine.py`: node_id+decision_store; close_position(); _on_risk_decision intent 记录
- `order.py`: 新增 to_dict()
- `node.py`: ExecutionEngine 构造参数; _cmd_close_position
- `command_handler.py`: CMD_CLOSE_POSITION 常量

#### Day 4: M06 + M08

| 执行者 | 模块 | 前置 | 文件 | 预估 |
|--------|------|------|------|------|
| trading-expert | **M06** | M05 完成 | `protection_engine.py` | 3-4h |
| backend-architect | **M08** | M05 完成 | `command_handler.py`, `node.py`, 新建 `audit_logger.py` | 3-4h |

**Phase 1 gate**: M02-M08 各模块验证清单全通过; 所有 unit test 全绿

---

### Phase 2: 集成层 (M09 + 集成测试) -- Day 5-7

**前置条件**: Phase 1 完成 (所有引擎就绪)
**估时**: 12-16h
**执行者**: frontend-architect (M09 主力) + qa-expert (集成测试)

#### frontend-architect: M09 WebAPI

| 步骤 | 文件 | 预估 |
|------|------|------|
| 2.1 | 新建 7 个文件 (response.py, alert_bridge.py, 4 个路由, audit 路由) | 4h |
| 2.2 | 修改 `deps.py`, `schemas.py` | 2h |
| 2.3 | 修改 9 个已有路由文件 (nodes/positions/risk/config/decisions/ai/trades/webhook/ws) | 4-6h |
| 2.4 | 修改 `app.py` (注册路由+异常处理+AlertBridge) | 1h |
| 2.5 | WebSocket 2s 快照增强 | 1h |

#### qa-expert: 集成测试

| 步骤 | 文件 | 预估 |
|------|------|------|
| 2.6 | `tests/integration/test_concurrent_rw.py` (DecisionStore 并发) | 2h |
| 2.7 | `tests/integration/test_decision_pipeline.py` (端到端链路) | 3h |
| 2.8 | `tests/conftest.py` (全局 fixtures) | 1h |
| 2.9 | 运行全部测试 + 修复 | 2h |

**Phase 2 gate**:
- 48 个 API 端点全部可访问
- WebSocket 2s 快照推送正常
- `pytest tests/` 全绿
- 并发读写压力测试通过

---

### Phase 3: 前端 (M10) -- Day 8-12

**前置条件**: Phase 2 完成 (WebAPI 48 端点可用)
**估时**: 16-20h
**执行者**: frontend-architect (独占)

| 步骤 | 内容 | 预估 |
|------|------|------|
| 3.1 | Vue3 项目初始化 + 路由 + 布局 | 2h |
| 3.2 | API client layer (10 个 api/*.ts 文件) | 2h |
| 3.3 | Pinia stores (8 个) + composables | 3h |
| 3.4 | Dashboard 页面 | 2h |
| 3.5 | Positions + Risk 页面 | 3h |
| 3.6 | DecisionLab 页面 (三表 JOIN 展示) | 3h |
| 3.7 | Settings + Alerts 页面 | 2h |
| 3.8 | WebSocket 集成 + 降级轮询 | 2h |

**Phase 3 gate**: 7 个页面全部渲染正常; WebSocket 实时更新工作

---

## 4. node.py 统一改动方案

`trading_node/node.py` 被 5 个模块修改, 必须统一处理以避免合并冲突。

### 4.1 建议: Phase 0 一次性完成所有 node.py 改动

```python
# 所有 node.py 改动汇总 (在 Phase 0 的 M01 中一起做)

# 1. __init__ 新增 self._node_id (M01)
self._node_id = f"{exchange}_{mode}"

# 2. _stage4_init_engines 改动:
#    a. DataEngine 构造加 node_id/redis_client (M02)
#    b. SignalEngine 构造加 node_id/decision_store (M03)
#    c. RiskEngine 构造加 node_id (M04, 已有 runtime_config)
#    d. ExecutionEngine 构造加 node_id/decision_store (M05)
#    e. ProtectionEngine 构造加 node_id/redis/decision_store (M06)
#    f. CommandHandler 构造 exchange→node_id (M08)

# 3. _register_commands 新增 (M08)
#    CMD_CLOSE_POSITION, CMD_STOP_STRATEGY

# 4. 新增 handler 方法 (M05+M08)
#    _cmd_close_position, _cmd_stop_strategy
```

### 4.2 替代方案: 每个 Phase 各改一部分

如果团队偏好逐步改动:
- Phase 0: 只加 self._node_id, 引擎构造参数暂用 fallback
- Phase 1: 各引擎团队改各自的构造参数
- Phase 2: 最终统一验证

**推荐**: 方案 4.1 (一次性改完, 避免重复合并)

---

## 5. 团队分工

### 5.1 按模块分配

| 团队成员 | Phase 0 | Phase 1 | Phase 2 | Phase 3 | 总工时 |
|---------|---------|---------|---------|---------|--------|
| **backend-architect** | M01 (3-4h) | M02 (4-6h) + M05 (5-7h) + M08 (3-4h) | - | - | 15-21h |
| **trading-expert** | - | M03 (2-3h) + M04 (4-6h) + M06 (3-4h) | - | - | 9-13h |
| **frontend-architect** | - | - | M09 (12-16h) | M10 (16-20h) | 28-36h |
| **qa-expert** | 验证 M01 | M07 (3-4h) | 集成测试 (8h) | - | 11-12h |

### 5.2 按日期分配

| 日期 | backend-architect | trading-expert | frontend-architect | qa-expert |
|------|-------------------|----------------|--------------------|---------  |
| Day 1 | M01 基础设施 | 待命 | 待命 | 验证 M01 |
| Day 2 | M02 DataEngine | M03 SignalEngine | 前端脚手架准备 | M07 DecisionStore |
| Day 3 | M05 ExecutionEngine | M04 RiskEngine | M09 WebAPI (新建文件) | M07 完成 + 测试 |
| Day 4 | M08 CommandHandler | M06 ProtectionEngine | M09 WebAPI (修改路由) | 集成测试编写 |
| Day 5 | 支援/review | 支援/review | M09 WebAPI (完成) | 集成测试执行 |
| Day 6-7 | Bug fix | Bug fix | M09 收尾 | 全量回归测试 |
| Day 8-12 | - | - | M10 前端 | 前端测试 |

---

## 6. 依赖拓扑与关键路径

```
M01 ──┬──▶ M02 ──┬──▶ M05 ──▶ M06
      │          │         ▲
      ├──▶ M03 ──┤         │
      │          │         │
      ├──▶ M04 ──┘    M08 ─┘
      │
      ├──▶ M07 (独立)
      │
      └──▶ M09 ──▶ M10

关键路径: M01 → M02 → M05 → M06 (最长串行链, 15-21h)
```

**依赖解读**:
- M02 只依赖 M01 (CacheKey, node_id)
- M03 依赖 M01 + M02 (CandleEvent)
- M04 依赖 M01 + M03 (SignalEvent, FilterChain)
- M05 依赖 M01 + M02 + M04 (RiskDecisionEvent)
- M06 依赖 M01 + M05 (ExecutionEngine)
- M07 只依赖 M01 (node_id) -- 可与 M02-M06 完全并行
- M08 依赖 M01 + M05 + M03 (Engine 引用)
- M09 依赖全部后端模块
- M10 依赖 M09

---

## 7. 集成测试里程碑

### 7.1 Phase 0 Gate (M01 完成)

| # | 检查项 | 验证方法 |
|---|--------|---------|
| 1 | `make_node_id("binance", "live")` == `"binance_live"` | unit test |
| 2 | 所有 CacheKey 方法返回正确 key | unit test |
| 3 | 已有测试全绿 (`pytest tests/`) | CI |
| 4 | RuntimeConfig 旧 key 迁移正确 | unit test |

### 7.2 Phase 1 Gate (引擎层完成)

| # | 检查项 | 验证方法 |
|---|--------|---------|
| 1 | CandleEvent → Cache + Redis 同步 | M02 unit test |
| 2 | Signal → FilterChain R0 预检 | M03 unit test |
| 3 | R1-R9 规则链通过/拒绝/削减 | M04 unit test (已有 + 新增 R9) |
| 4 | APPROVED → 订单提交 → FILLED | M05 unit test |
| 5 | FILLED → TP/SL 注册 → bracket 同步 | M06 unit test |
| 6 | DecisionStore 三表 CRUD + node_id | M07 unit test |
| 7 | CommandHandler 7 种命令分发 | M08 unit test |
| 8 | 端到端: CandleEvent → DecisionStore 三表 | integration test |

### 7.3 Phase 2 Gate (集成层完成)

| # | 检查项 | 验证方法 |
|---|--------|---------|
| 1 | 48 API 端点全部可访问 (HTTP 200/404/422) | TestClient |
| 2 | WebSocket 连接建立 + 2s 快照 | integration test |
| 3 | DecisionStore 并发: 1W+4R, 5s 无 locked | integration test |
| 4 | 写吞吐 >= 50/s | benchmark |
| 5 | API 响应 < 100ms (P95) | benchmark |
| 6 | `pytest tests/` 全绿 | CI |
| 7 | 告警 Redis→WS 推送 | integration test |

### 7.4 Phase 3 Gate (前端完成)

| # | 检查项 | 验证方法 |
|---|--------|---------|
| 1 | 7 个页面全部渲染 | 手动验证 |
| 2 | WebSocket 实时更新 | 手动验证 |
| 3 | API 错误降级 (网络断开) | 手动验证 |
| 4 | 移动端适配 (响应式) | 手动验证 |

---

## 8. 风险与缓解

| 风险 | 影响 | 概率 | 缓解措施 |
|------|------|------|---------|
| `node.py` 合并冲突 | 延迟 0.5-1 天 | 高 | Phase 0 一次性改完 (方案 4.1) |
| M04 R9 新规则 Bug | 风控误判 | 中 | R9 默认关闭, 通过 RuntimeConfig 启用 |
| SQLite WAL 并发问题 | 数据丢失 | 低 | 压力测试在 Phase 2 强制通过 |
| WebSocket 性能不足 | 前端卡顿 | 低 | 2s 快照 + 缓存上次结果 |
| 前端 M10 工时超标 | 延期 2-3 天 | 中 | 优先实现 Dashboard + Positions, 其余 v1.1 |

---

## 9. 快速参考: 各模块预估工时

| 模块 | 预估 | 涉及文件 | 新建 | 修改 |
|------|------|---------|------|------|
| M01 基础设施 | 3-4h | 8 | 3 | 5 |
| M02 DataEngine | 4-6h | 4 | 1 | 3 |
| M03 SignalEngine | 2-3h | 3 | 0 | 3 |
| M04 RiskEngine | 4-6h | 6 | 1 | 5 |
| M05 ExecutionEngine | 5-7h | 5 | 1 | 4 |
| M06 ProtectionEngine | 3-4h | 3 | 0 | 3 |
| M07 DecisionStore | 3-4h | 2 | 1 | 1 |
| M08 CommandHandler | 3-4h | 3 | 1 | 2 |
| M09 WebAPI | 12-16h | 18 | 7 | 11 |
| M10 前端 | 16-20h | 30+ | 30+ | 0 |
| **后端总计** | **40-54h** | **52** | **15** | **37** |
