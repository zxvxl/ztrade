# Z-Trade v1 模块设计 — 依赖关系与实施计划

**文档日期**: 2026-02-27
**版本**: 1.0 (初始规划)
**状态**: 规划中 - 专家团队设计阶段

---

## 目录

1. [模块依赖关系图](#模块依赖关系图)
2. [模块清单](#模块清单)
3. [实施时序](#实施时序)
4. [并行机会](#并行机会)
5. [关键路径](#关键路径)
6. [团队分工](#团队分工)
7. [风险和缓解](#风险和缓解)
8. [集成测试计划](#集成测试计划)

---

## 模块依赖关系图

```
                    M01 基础设施
                (NodeID, CacheKey, Enums)
                        ↓
        ┌───────────────┼───────────────┐
        ↓               ↓               ↓
      M02           M03            M08
   DataEngine    SignalEngine  CommandHandler
      (K线)      (信号生成)      (命令分发)
        ↓               ↓               ↓
        │            ┌──┴──┐           │
        ├────────────→ M04  ←──────────┤
        │         RiskEngine          │
        │            (风控)            │
        │               ↓              │
        ├──────────────→ M05 ←─────────┤
        │         ExecutionEngine      │
        │           (订单执行)          │
        ├──────────────→ M06 ←─────────┤
        │         ProtectionEngine     │
        │            (止盈止损)         │
        │               ↓              │
        └──────────────→ M07 ←─────────┘
                    DecisionStore
                   (决策持久化)
                        ↓
                      M09
                     WebAPI
                  (HTTP+WebSocket)
```

---

## 模块清单

| ID | 名称 | 职责 | 优先级 | 复杂度 | 工时 | 负责人 |
|----|------|------|--------|--------|------|--------|
| **M01** | 基础设施 | NodeID、CacheKey、Enums | P0 | ⭐ | ✅ 已完成 | — |
| **M02** | DataEngine | 实时K线数据存储和推送 | P0 | ⭐⭐ | 3-4h | backend-architect |
| **M03** | SignalEngine | 信号生成和R0预检 | P0 | ⭐⭐ | 2-3h | trading-expert |
| **M04** | RiskEngine | R1-R8风控检查 | P0 | ⭐⭐⭐ | 4-5h | trading-expert |
| **M05** | ExecutionEngine | 订单执行和幂等性 | P0 | ⭐⭐⭐ | 3-4h | backend-architect |
| **M06** | ProtectionEngine | 止盈止损保护 | P0 | ⭐⭐ | 2-3h | trading-expert |
| **M07** | DecisionStore | 数据库并发和持久化 | P0 | ⭐⭐⭐ | 3-4h | qa-expert |
| **M08** | CommandHandler | 命令队列分发 | P1 | ⭐⭐ | 2-3h | backend-architect |
| **M09** | WebAPI | HTTP/WebSocket网关 | P0 | ⭐⭐⭐⭐ | 6-8h | frontend-architect |
| **M10** | Portfolio | 仓位管理(已有) | P1 | — | 0h | — |

**总工时**: ~33-41小时 (单人约1周) / 并行约3-5天

---

## 实施时序

### Phase 1: 基础数据流（Day 1-2）

**目标**: 建立从K线→信号→风控的数据流

```
Day 1:
  ├─ M02: DataEngine (3-4h) ✓ backend-architect
  │   └─ 输出: K线存储到Redis, 新鲜度检测
  │
  └─ M03: SignalEngine (2-3h) ✓ trading-expert
      └─ 输出: 信号生成, R0预检

Day 2:
  ├─ M04: RiskEngine (4-5h) ✓ trading-expert
  │   └─ 输出: 风控决策, R1-R8检查
  │
  └─ M07: DecisionStore (3-4h) ✓ qa-expert (并行)
      └─ 输出: 决策持久化, 三表设计
```

### Phase 2: 执行和保护（Day 2-3）

**目标**: 完成从风控→订单→止盈止损的执行流

```
Day 3:
  ├─ M05: ExecutionEngine (3-4h) ✓ backend-architect
  │   └─ 依赖: M04 完成
  │   └─ 输出: 订单执行, 幂等性
  │
  ├─ M06: ProtectionEngine (2-3h) ✓ trading-expert
  │   └─ 依赖: M05 完成
  │   └─ 输出: TP/SL保护, 距离管理
  │
  └─ M08: CommandHandler (2-3h) ✓ backend-architect
      └─ 依赖: M07 完成
      └─ 输出: 命令分发, 审计日志
```

### Phase 3: 网关和集成（Day 3-4）

**目标**: 完成WebAPI, 整体集成测试

```
Day 4:
  ├─ M09: WebAPI (6-8h) ✓ frontend-architect
  │   └─ 依赖: M02-M08 完成 (快照数据源)
  │   └─ 输出: 47个API, WebSocket, Alert Publisher
  │
  └─ 集成测试 & 验证 (4-6h)
      └─ 依赖: 所有模块完成
      └─ 验证清单, 性能基准
```

---

## 并行机会

### 可以完全并行的任务

1. **M02 (DataEngine) + M03 (SignalEngine)**
   - 没有直接依赖
   - 建议 Day 1 同时开始

2. **M07 (DecisionStore) 设计 + M04 (RiskEngine) 设计**
   - 数据库schema设计可以和风控规则设计同时进行
   - 建议 Day 1-2 并行
   - 风控规则确定后, M07 可立即实现

3. **M08 (CommandHandler) 设计**
   - 可以和 M05/M06 同时设计
   - 建议 Day 3 并行
   - 无数据依赖, 只需接口清晰

### 建议并行分工

```
Day 1-2 (Data Pipeline):
  ┌─ backend-architect ─→ M02 DataEngine
  │
  ├─ trading-expert ──→ M03 SignalEngine + M04 RiskEngine
  │
  └─ qa-expert ───────→ M07 DecisionStore + TEST_FRAMEWORK

Day 3 (Execution Pipeline):
  ┌─ backend-architect ─→ M05 ExecutionEngine + M08 CommandHandler
  │
  └─ trading-expert ──→ M06 ProtectionEngine

Day 4 (Gateway):
  └─ frontend-architect → M09 WebAPI
```

---

## 关键路径

**Critical Path** (最长的依赖链):

```
M01 (基础)
  → M02 (K线)
  → M04 (风控，依赖信号)
  → M05 (执行)
  → M06 (保护)
  → M07 (持久化)
  → M09 (WebAPI)

总工时: 4 + 3 + 4 + 3 + 2 + 3 + 6 = 25 小时（最坏情况串行）
并行优化后: ~10-12 小时（4个专家同时工作）
```

### 关键阻塞点

| 阻塞点 | 影响 | 缓解方案 |
|--------|------|---------|
| M03 必须完成才能开始 M04 | trading-expert 被绑定 | M03 先做（2h快速版），M04 再补充细节 |
| M04 完成才能验证 M05 | 延后集成测试 | M04 输出接口定义, M05 可以用 Mock 开始 |
| M07 三表设计必须准确 | WebAPI 查询复杂 | qa-expert 在 Day 1-2 就要完成草稿 |
| M02/M03/M04/M05/M06 都要完成才能做 M09 | M09 工作量最后集中 | M09 可以边做边依赖，前 3 天就开始架构 |

---

## 团队分工

### 1. 后端架构师 (backend-architect)

**任务**: M02 → M05 → M08
**特点**: 串行关键路径，但可以用Mock并行

**时间表**:
- Day 1 (3-4h): M02 DataEngine 设计完成
- Day 2 (0.5h): 等待 M04 输出，M05 依赖确认
- Day 2-3 (3-4h): M05 ExecutionEngine 设计
- Day 3 (2-3h): M08 CommandHandler 设计
- Day 4 (2h): M05/M08 实现评审, WebAPI 支持

**关键交付物**:
- docs/modules/M02_DATA_ENGINE.md
- docs/modules/M05_EXECUTION_ENGINE.md
- docs/modules/M08_COMMAND_HANDLER.md

---

### 2. 交易系统专家 (trading-expert)

**任务**: M03 → M04 → M06
**特点**: 最复杂的业务逻辑, 全程参与验证

**时间表**:
- Day 1 (2-3h): M03 SignalEngine 快速设计
- Day 1-2 (4-5h): M04 RiskEngine 深度设计（最复杂）
- Day 3 (2-3h): M06 ProtectionEngine 设计
- Day 4 (2h): 参与 WebAPI 的风控/信号接口审核

**关键交付物**:
- docs/modules/M03_SIGNAL_ENGINE.md
- docs/modules/M04_RISK_ENGINE.md
- docs/modules/M06_PROTECTION_ENGINE.md

**关键责任**:
- R1-R8 规则 100% 正确
- R1 HALTED 70% 恢复机制清晰
- 性能目标：10s 内 100 条信号

---

### 3. 前端架构师 (frontend-architect)

**任务**: M09 + 47个API端点设计
**特点**: 阻塞最少，可以早开始架构

**时间表**:
- Day 1-3 (2-3h): API 路由和响应模型架构设计
- Day 2-4 (4-5h): 47个API完整定义（可以并行）
- Day 3-4 (2-3h): WebSocket 和 Alert Publisher 设计
- Day 4 (1-2h): 审计日志格式定义

**关键交付物**:
- docs/modules/M09_WEBAPI.md（可能很长）
- API 端点框架模板
- WebSocket 消息格式规范

**关键责任**:
- 所有47个API端点清晰定义
- 响应格式统一 {code, message, data}
- WebSocket 快照生成逻辑

---

### 4. 质量保证专家 (qa-expert)

**任务**: M07 + 全团队测试框架
**特点**: 贯穿整个设计阶段

**时间表**:
- Day 1-2 (2-3h): M07 DecisionStore 快速设计（并行M04）
- Day 1-4 (3-4h): 全团队 TEST_FRAMEWORK 设计
  - 单元测试模板
  - 集成测试计划
  - 验证清单模板
- Day 4-5 (4-6h): 全系统集成测试 & 验证

**关键交付物**:
- docs/modules/M07_DECISION_STORE.md
- docs/TEST_FRAMEWORK.md
- 验证清单（所有模块）

**关键责任**:
- SQLite 并发配置 (WAL + busy_timeout)
- 三表 JOIN 查询设计
- 并发性能目标: 1000 reads/s + 50 writes/s
- 测试框架对标行业最佳实践

---

## 风险和缓解

### 高风险

| 风险 | 概率 | 影响 | 缓解方案 |
|------|------|------|---------|
| M04 (RiskEngine) 需求变化 | 中 | 阻塞 M05/M06 | trading-expert Day 1 完成 R1-R8 详细设计 |
| M07 (DecisionStore) 并发问题 | 中 | 数据一致性 | qa-expert Day 1-2 完成 SQLite 配置验证 |
| M09 (WebAPI) 47个API遗漏 | 中 | 功能不完整 | frontend-architect 参考 V1_ARCHITECTURE_DESIGN §3.2 逐个检查 |
| 性能目标未达成 | 中 | 系统延迟 | 每个模块在设计时明确性能基准，Day 4 压测 |

### 中风险

| 风险 | 概率 | 影响 | 缓解方案 |
|------|------|------|---------|
| 模块接口不对齐 | 中 | 集成失败 | Day 2-3 进行接口对齐审核，定期同步 |
| 测试覆盖不足 | 低 | 上线问题 | qa-expert 提前制定测试框架，Day 1 共享 |
| Redis 内存溢出 | 低 | 系统故障 | M02 设计时明确内存上限 <100MB |

---

## 集成测试计划

### 阶段性集成

**Day 2 (M02 + M03 + M04)**:
```
测试场景: K线 → 信号生成 → 风控检查
验证点:
  ✅ Redis 正确存储 K线数据
  ✅ SignalEngine 识别信号
  ✅ RiskEngine R0-R8 规则触发正确
  ✅ DecisionStore signal_traces + risk_check_traces 写入
```

**Day 3 (+ M05 + M06 + M08)**:
```
测试场景: 完整交易流程 → 订单 → TP/SL
验证点:
  ✅ ExecutionEngine 下单成功
  ✅ ProtectionEngine 挂 TP/SL
  ✅ 止盈止损触发时平仓
  ✅ CommandHandler 接收命令
  ✅ order_intents 表和 bracket_orders 表数据一致
```

**Day 4 (+ M09 + WebAPI)**:
```
测试场景: 完整系统 + HTTP + WebSocket
验证点:
  ✅ WebSocket 2s 快照推送
  ✅ Alert 实时推送
  ✅ 47个API响应正确
  ✅ 断线降级：WS → HTTP 轮询
  ✅ 审计日志正确记录
```

### 压力测试

| 场景 | 目标 | 测试方法 |
|------|------|---------|
| K线存储 | 1000 point/s | 模拟 500 品种 × 2s K线 |
| 风控检查 | 100 signals/10s | 模拟同时生成 100 信号 |
| WebSocket | 100+ clients | 并发 100 个 WS 连接 |
| DecisionStore | 1000 reads/s + 50 writes/s | 并发读写 + 锁定测试 |
| 告警推送 | <100ms 延迟 | 测量 Redis Pub → WS 延迟 |

---

## 验证清单模板

每个模块都要有清晰的验证清单（所有模块由 qa-expert 统一提供模板）：

```markdown
### M02 DataEngine 验证清单

- [ ] CacheKey.candle("binance_live", "BTCUSDT", "1m") → "state:binance_live:candle:BTCUSDT:1m"
- [ ] Redis HASH candle 字段: open, high, low, close, volume, ts_open, ts_close
- [ ] 数据新鲜度检测: ts_close 在 30s 内 → 绿色，>30s → 黄色告警
- [ ] 性能: 1000 K线点/秒不卡顿
- [ ] 多品种并行不冲突
- [ ] 异常处理: 行情延迟时降级策略
- [ ] WebSocket 推送包含 candle 数据
```

---

## 下一步行动

### Week 1 (Day 1-4): 设计阶段

1. **立即启动**: 4个专家同时开始（Day 1 早晨）
2. **每日同步**: 18:00 团队 standup (15min)
   - 进度更新
   - 接口对齐
   - 问题解决
3. **中途检查点**:
   - Day 2 中午: M03 + M04 初稿，接口定义
   - Day 3 早晨: M05 + M06 初稿，与 M04 对齐
   - Day 4 早晨: M09 路由定义，与 M02-M08 对齐

### Week 2 (Day 5-10): 实施阶段

1. 各模块逐个实现代码（按 M01 的代码框架风格）
2. 日常集成测试 (Day 2-3 完成后开始)
3. 压力测试和性能调优 (Day 4 完成后)
4. 代码审核和 PR 合并

### 交付物

```
docs/modules/
├── M02_DATA_ENGINE.md
├── M03_SIGNAL_ENGINE.md
├── M04_RISK_ENGINE.md
├── M05_EXECUTION_ENGINE.md
├── M06_PROTECTION_ENGINE.md
├── M07_DECISION_STORE.md
├── M08_COMMAND_HANDLER.md
├── M09_WEBAPI.md
└── TEST_FRAMEWORK.md
```

所有文档遵循 M01_INFRASTRUCTURE.md 的结构和风格。

---

## 附录: 模块间接口清单

为确保集成无缝，以下接口需要在设计时明确：

| From | To | 接口 | 备注 |
|------|----|----|------|
| M02 | Redis | CacheKey.candle(), state:{node_id}:candle | DataEngine 写入 |
| M02 | M03 | CandleEvent | K线事件 |
| M03 | M01 | SignalType 枚举 | 信号方向 |
| M03 | M04 | SignalEvent | 信号输入 |
| M03 | M07 | signal_traces 写入 | DecisionStore 输出 |
| M04 | M05 | RiskDecisionEvent | 风控决策输出 |
| M04 | M07 | risk_check_traces 写入 | DecisionStore 输出 |
| M05 | M06 | OrderFilled | 订单成交事件 |
| M05 | M07 | order_intents 写入 | DecisionStore 输出 |
| M06 | Redis | CacheKey.bracket() | ProtectionEngine 更新 |
| M06 | M07 | bracket_orders 更新 | 止盈止损状态 |
| M08 | M05/M03 | CommandType + 回调 | 延迟注入模式 |
| M08 | M07 | 审计日志写入 | 操作审计 |
| M09 | Redis | 所有 CacheKey | WebAPI 读取 |
| M09 | M07 | DecisionStore 查询 | HTTP 接口 |
| M09 | Redis Pub/Sub | pub:{node_id}:alert | Alert Publisher |

所有接口在 Day 2-3 通过团队 standup 逐个确认。

---

**状态**: 规划完成，等待专家团队开始设计
**下一步**: 等待各专家确认收到任务，Day 1 开始工作
