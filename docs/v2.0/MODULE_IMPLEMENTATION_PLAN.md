# MODULE_IMPLEMENTATION_PLAN — v1 全模块实施路线图

**版本**: 1.0
**日期**: 2026-02-27
**编制**: backend-architect
**状态**: 待团队 lead 审批

---

## 1. 概览

### 1.1 模块设计完成度

| 模块 | 设计者 | 涉及文件 | 预估工时 | 状态 |
|------|--------|---------|---------|------|
| M01 Infrastructure | team-lead | 7 修改 + 3 新建 | 3-4h | 设计完成 |
| M02 DataEngine | backend-architect | 3 修改 + 1 新增 | 4-6h | 设计完成 |
| M03 SignalEngine | trading-expert | 3 修改 + 0 新建 | 2-3h | 设计完成 |
| M04 RiskEngine | trading-expert | 5 修改 + 1 新建 | 4-6h | 设计完成 |
| M05 ExecutionEngine | backend-architect | 4 修改 + 1 新增 | 5-7h | 设计完成 |
| M06 ProtectionEngine | trading-expert | 3 修改 + 0 新建 | 3-4h | 设计完成 |
| M07 DecisionStore | qa-expert | 1 修改 + 1 新建 | 3-4h | 设计完成 |
| M08 CommandHandler | backend-architect | 2 修改 + 1 新增 | 3-4h | 设计完成 |
| M09 WebAPI | frontend-architect | 11 修改 + 7 新建 | 12-16h | 设计完成 |
| M10 Frontend | frontend-architect | 全新 Vue3 项目 | 20-30h | 设计完成 |
| **合计** | | **~50 修改 + ~15 新建** | **60-84h** | |

### 1.2 依赖拓扑（DAG）

```
M01 (Infrastructure)  ← 零依赖，所有模块的基石
 ├── M02 (DataEngine)
 ├── M03 (SignalEngine)      ← 依赖 M01, M02
 ├── M04 (RiskEngine)        ← 依赖 M01, M02, M03
 ├── M05 (ExecutionEngine)   ← 依赖 M01, M04
 ├── M06 (ProtectionEngine)  ← 依赖 M01, M05
 ├── M07 (DecisionStore)     ← 依赖 M01 (被 M03-M06 写入)
 ├── M08 (CommandHandler)    ← 依赖 M01, M05, M03
 ├── M09 (WebAPI)            ← 依赖 M01-M08 (读取层)
 └── M10 (Frontend)          ← 依赖 M09

关键路径: M01 → M02 → M03 → M04 → M05 → M06
                                ↘ M07 (可并行)
                                ↘ M08 (可并行, 依赖 M05)
                                         ↘ M09 (需等大部分后端完成)
                                              ↘ M10 (独立前端项目)
```

---

## 2. 统一改动文件矩阵

### 2.1 按文件分组（检测冲突热点）

下表列出所有被多个模块修改的文件，标注每个模块的改动点。

| 文件路径 | M01 | M02 | M03 | M04 | M05 | M06 | M07 | M08 | M09 |
|----------|-----|-----|-----|-----|-----|-----|-----|-----|-----|
| `ztrade/trading_node/node.py` | node_id | DataEngine构造 | — | RiskEngine构造 | ExecEngine构造 | ProtEngine构造 | DecStore构造 | CmdHandler构造 + 命令注册 | — |
| `ztrade/infra/cache.py` | CacheKey重构 | — | — | — | — | — | — | — | — |
| `ztrade/infra/command_handler.py` | exchange→node_id | — | — | — | — | — | — | 审计+PONG增强 | — |
| `ztrade/infra/runtime_config.py` | key格式迁移 | — | — | — | — | — | — | — | — |
| `ztrade/infra/state_manager.py` | exchange→node_id | — | — | — | — | bracket方法 | — | — | — |
| `ztrade/data/data_engine.py` | — | Redis L2写入 | — | — | — | — | — | — | — |
| `ztrade/signal/signal_engine.py` | — | — | FilterChain+防重发+策略管理 | — | — | — | — | — | — |
| `ztrade/risk/risk_engine.py` | — | — | — | R9+Alert+导出+HALT | — | — | — | — | — |
| `ztrade/risk/risk_tracing.py` | — | — | — | node_id传播 | — | — | — | — | — |
| `ztrade/risk/rules/base.py` | — | — | — | RiskContext+strategy_id | — | — | — | — | — |
| `ztrade/execution/execution_engine.py` | — | — | — | — | close_position+intent | — | — | — | — |
| `ztrade/core/entities/order.py` | — | — | — | — | to_dict() | — | — | — | — |
| `ztrade/risk/protection_engine.py` | — | — | — | — | — | Redis+TP+距离+部分成交 | — | — | — |
| `ztrade/infra/decision_store.py` | — | — | — | — | — | — | node_id+alert+WAL | — | — |
| `ztrade/webapi/deps.py` | node_id | — | — | — | — | — | — | — | registry重构 |
| `ztrade/webapi/routes/*.py` | — | — | — | — | — | — | — | — | 6文件修改 |

**冲突热点**:
- `trading_node/node.py` — 被 8 个模块修改，是最高风险文件
- `infra/cache.py` — M01 重构 CacheKey，被所有模块间接依赖
- `infra/command_handler.py` — M01 + M08 双重修改

### 2.2 新建文件清单

| 文件路径 | 模块 | 说明 |
|----------|------|------|
| `ztrade/core/enums.py` | M01 | 统一枚举入口 |
| `ztrade/core/constants.py` | M01 | 全局常量 |
| `ztrade/core/node_id.py` | M01 | node_id 生成/解析 |
| `ztrade/risk/rules/r9_strategy_exposure.py` | M04 | R9 策略级持仓上限 |
| `ztrade/webapi/response.py` | M09 | 统一响应包装 |
| `ztrade/webapi/alert_bridge.py` | M09 | Redis→WS 告警桥接 |
| `ztrade/webapi/audit_logger.py` | M09 | JSONL 审计日志 |
| `ztrade/webapi/routes/alerts.py` | M09 | 告警 API |
| `ztrade/webapi/routes/strategy.py` | M09 | 策略 API |
| `ztrade/webapi/routes/market.py` | M09 | 行情 API |
| `ztrade/webapi/routes/audit.py` | M09 | 审计 API |
| `ztrade/webapi/routes/system.py` | M09 | 系统 API |
| `tests/unit/test_data_engine.py` | M02 | DataEngine 测试 |
| `tests/unit/test_execution_engine.py` | M05 | ExecutionEngine 测试 |
| `tests/unit/test_command_handler_m08.py` | M08 | CommandHandler 测试 |

---

## 3. 实施阶段划分

### Phase 0: 基石层（M01 单独实施）

**时间**: Day 2 上午 (3-4h)
**执行者**: 1 人
**理由**: 所有模块依赖 M01 的 node_id / CacheKey / enums，必须先完成

| 步骤 | 文件 | 改动 | 风险 |
|------|------|------|------|
| 0.1 | `ztrade/core/enums.py` (新建) | 统一枚举 | 低: 新文件，不影响现有 |
| 0.2 | `ztrade/core/constants.py` (新建) | 全局常量 | 低: 新文件 |
| 0.3 | `ztrade/core/node_id.py` (新建) | node_id 工具 | 低: 新文件 |
| 0.4 | `ztrade/infra/cache.py` (修改) | CacheKey 重构 | **高**: 影响所有模块 |
| 0.5 | `ztrade/infra/runtime_config.py` (修改) | key 格式迁移 | 中: 需验证 Redis 兼容 |
| 0.6 | `ztrade/infra/state_manager.py` (修改) | exchange→node_id | 中 |
| 0.7 | `ztrade/trading_node/node.py` (修改) | self._node_id 初始化 | **高**: 入口文件 |
| 0.8 | `ztrade/webapi/deps.py` (修改) | registry node_id | 中 |

**验证关卡**:
```bash
# Phase 0 完成后必须通过:
pytest tests/ -x --timeout=10  # 全量测试不 break
python -c "from ztrade.core.node_id import make_node_id; assert make_node_id('binance', 'live') == 'binance_live'"
python -c "from ztrade.infra.cache import CacheKey; assert CacheKey.candle('binance_live', 'BTCUSDT', '1m') == 'state:binance_live:candle:BTCUSDT:1m'"
```

---

### Phase 1: 数据层 + 决策存储（M02, M07 并行）

**时间**: Day 2 下午 (3-4h)
**执行者**: 2 人并行
**前置**: Phase 0 完成

```
     ┌─── M02 DataEngine ────┐
     │  (backend-architect)   │
     │  data_engine.py 改造   │
     │  + Redis L2 写入       │
     └────────────────────────┘
                                    可并行
     ┌─── M07 DecisionStore ──┐
     │  (qa-expert)            │
     │  decision_store.py 改造 │
     │  + WAL + alert_history  │
     └─────────────────────────┘
```

**M02 任务**:

| 步骤 | 文件 | 改动 |
|------|------|------|
| 1.1 | `ztrade/data/data_engine.py` | 新增 node_id, redis_client 参数; _sync_candle_to_redis(); get_latest_candle_ts() |
| 1.2 | `ztrade/trading_node/node.py` | DataEngine 构造传入 node_id + redis_client |
| 1.3 | `tests/unit/test_data_engine.py` (新建) | 单元测试 |

**M07 任务**:

| 步骤 | 文件 | 改动 |
|------|------|------|
| 1.4 | `ztrade/infra/decision_store.py` | WAL 配置; _migrate_node_id; alert_history 表; save 方法加 node_id |
| 1.5 | `ztrade/webapi/routes/decisions.py` | node_id 过滤 |

**验证关卡**:
```bash
pytest tests/unit/test_data_engine.py -v
# 手动验证: Redis 中 state:binance_live:candle:BTCUSDT:1m 有数据
```

---

### Phase 2: 信号 + 风控链（M03, M04 串行）

**时间**: Day 3 上午 (4-6h)
**执行者**: 1-2 人
**前置**: Phase 1 完成 (M02 + M07)

```
M03 SignalEngine ──▶ M04 RiskEngine
  (2-3h)              (4-6h)
```

**M03 任务**:

| 步骤 | 文件 | 改动 |
|------|------|------|
| 2.1 | `ztrade/signal/signal_engine.py` | FilterChain R0-b2/R0-c/R0-d; _in_risk_callback; node_id; get_strategies() |
| 2.2 | `ztrade/trading_node/node.py` | SignalEngine 构造传入 node_id |

**M04 任务**:

| 步骤 | 文件 | 改动 |
|------|------|------|
| 2.3 | `ztrade/risk/rules/r9_strategy_exposure.py` (新建) | R9 规则 |
| 2.4 | `ztrade/risk/rules/__init__.py` | R9 export |
| 2.5 | `ztrade/risk/rules/base.py` | RiskContext 加 strategy_id |
| 2.6 | `ztrade/risk/risk_engine.py` | R9 集成; AlertPublisher; get_daily_stats; HALT 增强 |
| 2.7 | `ztrade/risk/risk_tracing.py` | node_id 传播 |
| 2.8 | `ztrade/trading_node/node.py` | RiskEngine 构造传入 node_id |

**验证关卡**:
```bash
pytest tests/ -k "signal or risk" -v
# 验证: HALTED 状态 → 所有信号被 R0 拒绝
# 验证: R9 新规则 PASS/REJECT 正确
```

---

### Phase 3: 执行 + 保护 + 命令（M05, M06, M08 混合并行）

**时间**: Day 3 下午 (5-7h)
**执行者**: 2-3 人
**前置**: Phase 2 完成 (M04)

```
     ┌─── M05 ExecutionEngine ──┐
     │  (4-5h)                   │
     │  close_position()         │─────┐
     │  Order.to_dict()          │     │
     └───────────────────────────┘     │
                                       ▼
     ┌─── M06 ProtectionEngine ──┐    ┌─── M08 CommandHandler ──┐
     │  (3-4h, 需等 M05 完成)     │    │  (2-3h, 需等 M05 完成)  │
     │  Redis bracket 同步       │    │  CLOSE_POSITION 注册     │
     │  TP 订单提交               │    │  STOP_STRATEGY 注册      │
     │  距离计算                   │    │  审计日志                 │
     └────────────────────────────┘    └──────────────────────────┘
```

**M05 任务**:

| 步骤 | 文件 | 改动 |
|------|------|------|
| 3.1 | `ztrade/core/entities/order.py` | 新增 to_dict() 方法 |
| 3.2 | `ztrade/execution/execution_engine.py` | node_id; decision_store; close_position() |
| 3.3 | `ztrade/trading_node/node.py` | ExecutionEngine 构造传入 node_id + decision_store |
| 3.4 | `tests/unit/test_execution_engine.py` (新建) | 单元测试 |

**M06 任务** (M05 完成后开始):

| 步骤 | 文件 | 改动 |
|------|------|------|
| 3.5 | `ztrade/risk/protection_engine.py` | node_id; Redis sync; TP 订单; 距离计算; 部分成交 |
| 3.6 | `ztrade/infra/state_manager.py` | delete_bracket() 方法 |
| 3.7 | `ztrade/trading_node/node.py` | ProtectionEngine 构造传入 node_id |

**M08 任务** (M05 完成后开始, 与 M06 并行):

| 步骤 | 文件 | 改动 |
|------|------|------|
| 3.8 | `ztrade/infra/command_handler.py` | 审计日志; PONG 增强; 新常量 |
| 3.9 | `ztrade/trading_node/node.py` | _cmd_close_position + _cmd_stop_strategy |
| 3.10 | `tests/unit/test_command_handler_m08.py` (新建) | 单元测试 |

**验证关卡**:
```bash
pytest tests/unit/test_execution_engine.py tests/unit/test_command_handler_m08.py -v
# 手动验证: inject CLOSE_POSITION 命令 → 平仓订单创建
# 手动验证: Redis bracket key 写入/删除正确
```

---

### Phase 4: WebAPI 层（M09）

**时间**: Day 4 (12-16h, 可跨 2 天)
**执行者**: 1-2 人
**前置**: Phase 3 完成 (全部后端模块)

| 步骤 | 文件 | 改动 |
|------|------|------|
| 4.1 | 新建 7 个文件 | response.py, alert_bridge.py, audit_logger.py, 4 个路由文件 |
| 4.2 | `ztrade/webapi/deps.py` | registry 重构 |
| 4.3 | `ztrade/webapi/schemas.py` | 新增/修改 Pydantic model |
| 4.4 | 6 个现有路由文件 | node_id 迁移 + 新端点 + 统一响应 |
| 4.5 | `ztrade/webapi/routes/ws.py` | snapshot 增加 candles + risk + bracket |

**验证关卡**:
```bash
# 启动 WebAPI 测试:
uvicorn ztrade.webapi.app:app --host 0.0.0.0 --port 8000
curl http://localhost:8000/api/v1/nodes
curl http://localhost:8000/api/v1/risk/binance?mode=live
# WebSocket 验证: wscat -c ws://localhost:8000/ws → 确认 candles 字段存在
```

---

### Phase 5: 前端（M10）

**时间**: Day 4-6 (20-30h)
**执行者**: 前端独立
**前置**: Phase 4 的 REST API 可用

独立前端项目，可与 Phase 4 部分并行（mock API）。不在本文档详述。

---

## 4. trading_node/node.py 合并策略

此文件被 8 个模块修改，是最高冲突风险文件。推荐以下合并顺序：

```python
# ztrade/trading_node/node.py 改动合并顺序

class TradingNode:
    def __init__(self, ...):
        # Phase 0 (M01): 新增 self._node_id
        self._node_id = make_node_id(exchange, mode)

    def _stage4_init_engines(self):
        # Phase 0 (M01): Cache 传入 node_id
        self._cache = Cache(node_id=self._node_id, ...)

        # Phase 1 (M02): DataEngine 传入 node_id + redis
        self._data_engine = DataEngine(
            ..., node_id=self._node_id, redis_client=self._redis,
        )

        # Phase 1 (M07): DecisionStore 传入 node_id
        self._decision_store = DecisionStore(
            ..., node_id=self._node_id,
        )

        # Phase 2 (M03): SignalEngine 传入 node_id
        self._signal_engine = SignalEngine(
            ..., node_id=self._node_id,
        )

        # Phase 2 (M04): RiskEngine 传入 node_id
        self._risk_engine = RiskEngine(
            ..., node_id=self._node_id,
        )

        # Phase 3 (M05): ExecutionEngine 传入 node_id + decision_store
        self._execution_engine = ExecutionEngine(
            ..., node_id=self._node_id,
            decision_store=self._decision_store,
        )

        # Phase 3 (M06): ProtectionEngine 传入 node_id
        self._protection_engine = ProtectionEngine(
            ..., node_id=self._node_id,
        )

        # Phase 3 (M08): CommandHandler 传入 node_id
        self._command_handler = CommandHandler(
            node_id=self._node_id, redis_client=self._redis,
        )

        # Phase 3 (M08): 命令注册
        self._register_commands()

    def _register_commands(self):
        # Phase 0 (M01): 基础命令
        self._command_handler.register("SHUTDOWN", self._cmd_shutdown)
        self._command_handler.register("RESTART", self._cmd_restart)
        self._command_handler.register("PAUSE", self._cmd_pause)
        self._command_handler.register("RESUME", self._cmd_resume)

        # Phase 3 (M08): 新增命令
        self._command_handler.register("CLOSE_POSITION", self._cmd_close_position)
        self._command_handler.register("STOP_STRATEGY", self._cmd_stop_strategy)

    # Phase 3 (M08): 新增 handler 方法
    def _cmd_close_position(self, cmd): ...
    def _cmd_stop_strategy(self, cmd): ...
```

**建议**: 每个 Phase 完成后 git commit + tag，方便回溯。

---

## 5. 风险矩阵与缓解

| 风险 | 概率 | 影响 | 缓解措施 |
|------|------|------|---------|
| CacheKey 重构导致现有测试失败 | 高 | 高 | Phase 0 结束后立即跑全量测试；保留旧 key 兼容层 |
| node.py 多模块合并冲突 | 高 | 中 | 按 Phase 顺序逐步合并；每步 commit |
| Redis key 格式变更导致线上数据丢失 | 中 | 高 | RuntimeConfig._load_from_redis 中加迁移逻辑 (已在 M01 设计) |
| DecisionStore SQLite 并发写入死锁 | 中 | 高 | WAL 模式 + busy_timeout=5000 (M07 设计) |
| Order.to_dict() 遗漏导致 Redis 序列化不完整 | 低 | 中 | 单元测试验证 13 个字段完整性 |
| 前后端联调延迟 | 高 | 中 | Phase 4 提供 Swagger UI 供前端自测 |

---

## 6. 每日里程碑

| Day | 目标 | 交付物 | 验证方式 |
|-----|------|--------|---------|
| Day 2 AM | Phase 0: M01 基石层 | node_id + CacheKey + enums + constants | pytest 全量通过 |
| Day 2 PM | Phase 1: M02 + M07 | DataEngine Redis L2 + DecisionStore WAL | Redis candle key 有数据 |
| Day 3 AM | Phase 2: M03 + M04 | FilterChain R0 + R9 规则 + HALT 增强 | HALTED 下信号被拒 |
| Day 3 PM | Phase 3: M05 + M06 + M08 | close_position + bracket Redis + 审计 | CLOSE_POSITION 命令端到端 |
| Day 4 | Phase 4: M09 WebAPI | 48 API + WebSocket 增强 | curl + wscat 验证 |
| Day 5-6 | Phase 5: M10 前端 | Vue3 SPA 基本框架 | 浏览器访问仪表盘 |

---

## 7. 并行实施人员分配建议

| 角色 | Day 2 AM | Day 2 PM | Day 3 AM | Day 3 PM | Day 4 |
|------|----------|----------|----------|----------|-------|
| backend-architect | M01 | **M02** | M03 辅助 | **M05** + **M08** | M09 辅助 |
| trading-expert | review M01 | review M02 | **M03** + **M04** | **M06** | review |
| frontend-architect | M10 骨架 | M10 骨架 | M10 组件 | M10 组件 | **M09** |
| qa-expert | 测试环境 | **M07** | 集成测试 | 集成测试 | 端到端测试 |

**黄金规则**: 同一文件同一时间只有一个人修改。`trading_node/node.py` 按 Phase 顺序，每个 Phase 指定一个人合并。

---

## 8. 回滚策略

```
每个 Phase 完成后:
  git add -A
  git commit -m "Phase X: {模块列表} 实施完成"
  git tag phase-X-done

回滚:
  git revert phase-X-done..HEAD  (撤销后续改动)
  或
  git checkout phase-X-done -- ztrade/  (恢复到该阶段)

注意: 不使用 git reset --hard (保留历史)
```
