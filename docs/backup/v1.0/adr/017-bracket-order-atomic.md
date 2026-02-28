# ADR-017: 原子入场策略（Bracket Order）

## 元信息

| 项目 | 内容 |
|------|------|
| 状态 | 已采纳 |
| 日期 | 2025-12-05 |
| 版本 | 1.0 |

## 背景

在传统的分步提交模式下，入场和止损是两个独立的订单：

```
1. 提交入场订单
2. 等待入场成交
3. 提交止损订单
4. 等待止损确认
```

这种模式存在 **时延风险**：

| 风险点 | 说明 |
|--------|------|
| 步骤 2→3 之间 | 入场成交到止损提交之间有时间窗口 |
| 步骤 3→4 之间 | 止损提交到确认之间有时间窗口 |
| 极端行情 | 时延窗口内发生极端波动，持仓无保护 |
| 网络延迟 | 网络抖动可能放大时延窗口 |

## 决策

### 1. 优先使用 Bracket Order

Bracket Order 是一个由三个订单组成的链：
- **入场订单**：开仓
- **止损订单**：保护
- **止盈订单**：可选

**原子性**：入场成交时，止损订单立即在交易所端激活，消除时延窗口。

### 2. 交易所支持情况

| 交易所 | Bracket Order | OCO | 备注 |
|--------|---------------|-----|------|
| Binance Futures | ✅ | ✅ | 支持 |
| OKX | ✅ | ✅ | 支持 |
| Bybit | ✅ | ✅ | 支持 |

主流加密货币合约交易所均支持。

### 3. 实现策略

```
ExecutionEngine 提交入场订单时:
    │
    ▼
检查交易所是否支持 Bracket Order
    │
    ├─ 支持 → 方案 A: 原子提交
    │
    └─ 不支持 → 方案 B: 分步提交
```

**方案 A: 原子提交（优先）**

```python
if exchange.supports_bracket_order():
    bracket = BracketOrder(
        entry=entry_order,
        stop_loss=StopOrder(price=stop_price, qty=qty),
        take_profit=TakeProfitOrder(price=tp_price, qty=qty)  # 可选
    )
    result = exchange.submit_bracket_order(bracket)
    
    # 成功后通知 ProtectionEngine
    publish(ProtectionActiveEvent(position_id, result.stop_order_id))
```

特点：
- 入场成交时止损立即生效
- 零时延
- ProtectionEngine 只需跟踪状态

**方案 B: 分步提交（备用）**

```python
else:
    result = exchange.submit_order(entry_order)
    # ProtectionEngine 收到 PositionEvent 后创建止损
```

特点：
- 入场成交后再提交止损
- 典型时延 < 100ms
- 本地监控兜底

### 4. ProtectionEngine 行为调整

| 场景 | ProtectionEngine 行为 |
|------|----------------------|
| Bracket Order 成功 | 收到 ProtectionActiveEvent，只需跟踪状态 |
| 分步提交 | 收到 PositionEvent，创建止损订单 |

### 5. 交易所能力检测

```python
class ExchangeAdapter:
    def supports_bracket_order(self) -> bool:
        """检测交易所是否支持 Bracket Order"""
        return self.exchange_type in ["binance_futures", "okx", "bybit"]
    
    def submit_bracket_order(self, bracket: BracketOrder) -> BracketResult:
        """提交 Bracket Order"""
        ...
```

## 替代方案

| 方案 | 描述 | 放弃原因 |
|------|------|----------|
| 只用分步提交 | 所有场景都分两步提交 | 存在时延风险 |
| 只用 Bracket Order | 强制要求交易所支持 | 限制交易所选择 |
| 本地模拟原子性 | 用锁/事务模拟 | 无法真正消除时延 |

## 后果

**好处：**
- 消除入场到止损之间的时延风险
- 在交易所端保证原子性
- 不支持时有备用方案

**代价：**
- 需要维护两套提交逻辑
- 需要检测交易所能力
- Bracket Order 的部分成交处理需要额外逻辑

## 影响的模块

- ExecutionEngine（Bracket Order 提交）
- ExchangeAdapter（能力检测、API 实现）
- ProtectionEngine（状态跟踪调整）

## 相关 ADR

- [ADR-015: ProtectionEngine 设计](./015-protection-engine.md)
