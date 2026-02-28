# ADR-015: ProtectionEngine 持仓保护引擎

## 元信息

| 项目 | 内容 |
|------|------|
| 状态 | 已采纳 |
| 日期 | 2025-12-05 |
| 版本 | 1.0 |

## 背景

在交易系统中，持仓保护是核心风控能力。需要解决以下问题：

| 问题 | 风险 |
|------|------|
| 持仓无止损保护 | 单笔交易亏损无上限 |
| 止损订单提交失败 | 持仓暴露在风险中 |
| 系统宕机/断网 | 本地止损无法执行 |
| 入场到止损之间存在时延 | 时延窗口内发生极端行情 |

需要设计 ProtectionEngine 统一管理持仓保护。

## 决策

### 1. 核心原则

**仓位即保护，无保护不持仓**

每个持仓必须有对应的止损保护。系统启动时校验所有活跃持仓是否有止损，发现孤立持仓则记录 CRITICAL 日志。

### 2. 架构位置与职责

```
                    PositionEvent
                         ↓
ExecutionEngine → ProtectionEngine → StopOrderEvent → ExecutionEngine
                         ↓
                   CandleEvent (价格监控)
                         ↓
                   本地止损触发 (兜底)
```

| 职责 | ProtectionEngine | ExecutionEngine |
|------|------------------|-----------------|
| 止损价计算 | ❌ (来自 Signal) | ❌ |
| 止损订单创建 | ✅ 发起请求 | ✅ 执行下单 |
| 止损订单追踪 | ✅ | ❌ |
| 移动止损计算 | ✅ | ❌ |
| 本地价格监控 | ✅ | ❌ |
| Bracket Order | ❌ | ✅ |

### 3. 双重保护机制

**交易所止损（主）**：
- 使用交易所 STOP_MARKET 订单
- 交易所端执行，断网/宕机时仍有效

**本地监控（备）**：
- 监控 Cache 中的 last_price
- 价格触及止损位时，检查交易所订单状态
- 交易所未触发则发送 MARKET 平仓单

```
触发条件:
  LONG:  last_price <= stop_loss × 1.001
  SHORT: last_price >= stop_loss × 0.999
```

**一仓一止损约束**：
- 每个持仓只能有一个活跃止损订单
- 修改止损 = 取消旧订单 + 创建新订单（或 modify_order）
- 防止重复止损导致的超卖

### 4. 仓位变更同步

持仓数量变更时需同步调整止损：

| 场景 | 处理 |
|------|------|
| 部分平仓 | 按比例调整止损订单数量 |
| 加仓 | 重新计算止损（根据策略配置） |
| 全部平仓 | 取消止损订单，清理 Protection |

### 5. 止损失败处理

```
止损订单提交
    │
    ├─ 成功 → 等待交易所确认
    │           │
    │           ├─ 30s 内确认 → ACTIVE
    │           │
    │           └─ 30s 超时 → 升级处理
    │
    └─ 失败 → 重试 (最多 3 次，间隔 500ms)
                │
                └─ 3 次失败 → 升级处理

升级处理:
  1. 发送紧急报警
  2. 启用本地监控
  3. 尝试 MARKET 单平仓
  4. 人工介入标记
```

### 6. 止盈管理

止盈为可选功能，处理策略与止损不同：

| 场景 | 处理 |
|------|------|
| 提交失败 | 重试 2 次 |
| 2 次失败 | 记录 WARN 日志，不影响持仓 |
| 不升级 | 止盈非强制，不触发紧急处理 |

### 7. 止损状态机

```
                    ┌─────────────┐
                    │   PENDING   │ 止损订单提交中
                    └──────┬──────┘
                           │ 交易所确认
                           ▼
                    ┌─────────────┐
        ┌──────────│   ACTIVE    │ 止损订单生效
        │          └──────┬──────┘
        │                 │ 价格触发
        │                 ▼
        │          ┌─────────────┐
        │          │  TRIGGERED  │ 止损已执行
        │          └─────────────┘
        │
        │ 提交失败/超时
        ▼
  ┌─────────────┐
  │   FAILED    │ → 启用本地监控 → MARKET 平仓
  └─────────────┘
```

### 8. 内部数据结构

```python
@dataclass
class Protection:
    position_id: str
    symbol: str
    direction: str              # LONG / SHORT
    quantity: Decimal
    
    # 止损
    stop_price: Decimal
    stop_order_id: Optional[str]
    stop_status: str            # PENDING / ACTIVE / TRIGGERED / FAILED
    exchange_confirmed: bool
    
    # 止盈
    take_profit_price: Optional[Decimal]
    take_profit_order_id: Optional[str]
    
    # 移动止损
    trailing_activated: bool
    extreme_price: Optional[Decimal]
    
    # 本地监控
    local_monitoring: bool
    
    # 时间戳
    created_at: datetime
    updated_at: datetime
```

### 9. 配置参数

```yaml
protection_engine:
  # 止损重试
  stop_loss_retry_count: 3
  stop_loss_retry_interval_ms: 500
  stop_loss_timeout_seconds: 30
  
  # 本地监控
  local_monitoring_tolerance: 0.001
  price_check_interval_ms: 100
  
  # 止盈
  take_profit_retry_count: 2
```

### 10. 监控指标

| 指标 | 阈值 | 报警 |
|------|------|------|
| stop_loss_setup_latency_ms | > 1000 | ERROR |
| stop_loss_failure_rate | > 1% | ERROR |
| local_trigger_count | > 0 | WARN |
| unprotected_position_count | > 0 | CRITICAL |

## 替代方案

| 方案 | 描述 | 放弃原因 |
|------|------|----------|
| 纯交易所止损 | 只依赖交易所订单 | 订单失败时无兜底 |
| 纯本地止损 | 只使用本地监控 | 断网/宕机时无法保护 |
| 止损逻辑放在 ExecutionEngine | 不单独设置引擎 | 职责不清，代码耦合 |
| 止盈与止损同等处理 | 止盈失败也升级 | 止盈非强制，不应阻断交易 |

## 后果

**好处：**
- 每个持仓都有明确的保护状态
- 交易所止损 + 本地监控双重保障
- 止损失败有完整的升级处理流程
- 状态可追踪、可监控

**代价：**
- 需要维护止损订单与持仓的关联
- 本地监控消耗计算资源

## 影响的模块

- ProtectionEngine（新增）
- ExecutionEngine（Bracket Order 支持）
- SignalEngine（提供止损价）
- CacheLayer（提供 last_price）

## 相关 ADR

- [ADR-016: 移动止损策略](./016-trailing-stop-strategy.md)
- [ADR-017: 原子入场策略](./017-bracket-order-atomic.md)
