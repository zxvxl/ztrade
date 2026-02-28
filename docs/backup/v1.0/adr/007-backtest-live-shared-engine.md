# ADR-007: 回测与实盘共用核心引擎

## 元信息

| 项目 | 内容 |
|------|------|
| 状态 | 已采纳 |
| 日期 | 2025-12-03 |
| 版本 | 1.0 |

## 背景

Z-Trade 的核心目标之一是"回测实盘一体"：
- 同一套策略代码，无缝切换回测和实盘
- 回测结果要能反映实盘表现

需要决定回测和实盘如何共用代码。

## 决策

共用 5 个核心引擎，通过接口抽象切换数据源和执行器：

```
┌─────────────────────────────────────┐
│         共用核心引擎                 │
│  DataEngine  SignalEngine           │
│  RiskEngine  Portfolio              │
└─────────────────┬───────────────────┘
                  │
       ┌──────────┴──────────┐
       ▼                     ▼
   实盘实现              回测实现
   · MarketDataAdapter   · HistoricalDataSource
   · ExecutionAdapter    · BacktestExecutor
   · SystemClock         · SimulatedClock
```

**接口抽象：**

| 接口 | 职责 | 实盘实现 | 回测实现 |
|------|------|----------|----------|
| IDataSource | 提供 K 线数据 | MarketDataAdapter | HistoricalDataSource |
| IExecutor | 执行订单 | ExecutionAdapter | BacktestExecutor |
| IClock | 提供时间 | SystemClock | SimulatedClock |
| IMessageBus | 事件分发 | LiveMessageBus | BacktestMessageBus |

## 替代方案

| 方案 | 描述 | 放弃原因 |
|------|------|----------|
| 回测独立实现 | 回测引擎完全独立开发 | 无法保证与实盘一致，维护成本翻倍 |
| 用第三方回测框架 | 使用 Backtrader/Jesse 等 | 策略代码无法复用，需要适配 |

## 后果

**好处：**
- 回测和实盘行为一致
- 策略代码无需修改即可切换
- 核心逻辑只维护一份

**代价：**
- 需要维护接口抽象层
- 核心引擎设计时需要考虑两种模式的兼容性
- 调试时需要区分是接口实现的问题还是核心逻辑的问题

## 影响的模块

- DataEngine
- SignalEngine
- RiskEngine
- ExecutionEngine
- Portfolio
- 所有接口实现类
