# 架构决策记录 (ADR)

本目录记录 Z-Trade 系统的所有重要架构决策。

## 什么是 ADR？

ADR（Architecture Decision Record）记录架构设计过程中的重要决策，包括：
- 决策的背景和原因
- 考虑过的替代方案
- 最终选择及其后果

## 为什么需要 ADR？

- **可追溯**：后续开发能理解"为什么这样设计"
- **不丢失**：决策的上下文不会随时间遗忘
- **可检查**：模块设计是否符合架构约束
- **可演进**：决策可以标记"已废弃"并说明原因

## ADR 索引

### 系统架构

| 编号 | 决策 | 状态 | 日期 |
|------|------|------|------|
| [ADR-001](001-five-layer-architecture.md) | 五层架构划分 | 已采纳 | 2025-12-03 |
| [ADR-002](002-multi-exchange-isolation.md) | 每交易所独立进程 | 已采纳 | 2025-12-03 |

### 数据流

| 编号 | 决策 | 状态 | 日期 |
|------|------|------|------|
| [ADR-003](003-redis-data-flow.md) | Redis 四种数据流 | 已采纳 | 2025-12-03 |
| [ADR-010](010-candle-data-lifecycle.md) | K 线数据生命周期 | 已采纳 | 2025-12-03 |

### 接口设计

| 编号 | 决策 | 状态 | 日期 |
|------|------|------|------|
| [ADR-004](004-webapi-unified-interface.md) | WebAPI 统一对外接口 | 已采纳 | 2025-12-03 |
| [ADR-005](005-webhook-routing.md) | Webhook 信号路由机制 | 已采纳 | 2025-12-03 |
| [ADR-006](006-trading-node-components.md) | Trading Node 内部组件划分 | 已采纳 | 2025-12-03 |

### 回测架构

| 编号 | 决策 | 状态 | 日期 |
|------|------|------|------|
| [ADR-007](007-backtest-live-shared-engine.md) | 回测与实盘共用核心引擎 | 已采纳 | 2025-12-03 |
| [ADR-008](008-running-modes.md) | 三种运行模式定义 | 已采纳 | 2025-12-03 |
| [ADR-009](009-clock-abstraction.md) | 时钟抽象规则 | 已采纳 | 2025-12-03 |
| [ADR-018](018-event-sourcing-backtest-consistency.md) | 事件溯源与回测一致性 | 已采纳 | 2025-12-05 |

### 配置管理

| 编号 | 决策 | 状态 | 日期 |
|------|------|------|------|
| [ADR-011](011-config-layered-architecture.md) | 配置分层架构 | 已采纳 | 2025-12-04 |

### 进程管理

| 编号 | 决策 | 状态 | 日期 |
|------|------|------|------|
| [ADR-012](012-process-lifecycle.md) | 进程生命周期管理 | 已采纳 | 2025-12-04 |

### 异常处理

| 编号 | 决策 | 状态 | 日期 |
|------|------|------|------|
| [ADR-013](013-error-handling.md) | 异常处理机制 | 已采纳 | 2025-12-04 |

### 缓存与保护

| 编号 | 决策 | 状态 | 日期 |
|------|------|------|------|
| [ADR-014](014-cache-layer-design.md) | Cache 层架构设计 | 已采纳 | 2025-12-05 |
| [ADR-015](015-protection-engine.md) | ProtectionEngine 持仓保护引擎 | 已采纳 | 2025-12-05 |
| [ADR-016](016-trailing-stop-strategy.md) | 移动止损策略（ATR 动态） | 已采纳 | 2025-12-05 |
| [ADR-017](017-bracket-order-atomic.md) | 原子入场策略（Bracket Order） | 已采纳 | 2025-12-05 |

## 使用方式

### 创建新 ADR

1. 复制模板 `../templates/adr-template.md`
2. 按编号命名，如 `011-xxx.md`
3. 填写内容
4. 更新本索引

### 模块设计引用 ADR

模块详细设计文档必须在开头声明相关的 ADR：

```markdown
## 相关架构决策
- [ADR-001: 五层架构划分](../adr/001-five-layer-architecture.md)
- [ADR-007: 回测与实盘共用核心引擎](../adr/007-backtest-live-shared-engine.md)
```
