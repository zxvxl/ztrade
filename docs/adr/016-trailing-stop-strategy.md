# ADR-016: 移动止损策略（ATR 动态）

## 元信息

| 项目 | 内容 |
|------|------|
| 状态 | 已采纳 |
| 日期 | 2025-12-05 |
| 版本 | 1.0 |

## 背景

固定止损存在以下问题：

| 问题 | 影响 |
|------|------|
| 盈利无法锁定 | 价格大幅上涨后回落，利润全部回吐 |
| 止损位固定 | 无法适应市场波动变化 |
| 趋势跟踪能力弱 | 在趋势行情中过早离场 |

需要实现移动止损（Trailing Stop），在保护利润的同时跟踪趋势。

## 决策

### 1. 采用 ATR 动态移动止损

选择 ATR（Average True Range）作为移动止损的计算基准：

```
trailing_stop:
  enabled: true
  activation_atr: 1.0      # 盈利达到 1.0 ATR 时激活
  trail_step_atr: 0.5      # 每 0.5 ATR 移动一次
  trail_distance_atr: 1.5  # 保持与极值 1.5 ATR 距离
```

**为什么选择 ATR**：
- ATR 反映市场真实波动幅度
- 自动适应不同品种、不同时期的波动性
- 避免固定点数/百分比在不同市场环境下失效

### 2. 移动止损流程

```
持仓浮盈 >= activation_atr × ATR
    │
    ▼
激活移动止损，记录 extreme_price
    │
    ▼
价格向有利方向移动
    │
    └─ 更新 extreme_price
         │
         ▼
    检查是否需要移动止损
         │
         └─ 新止损 > 当前止损？
              │
              ├─ 是 → 修改交易所止损单
              │
              └─ 否 → 保持（止损只能向有利方向移动）
```

### 3. 止损计算公式

**LONG 持仓**：
```
新止损 = highest_price - trail_distance_atr × ATR

触发移动条件:
  highest_price - 上次计算时的highest_price >= trail_step_atr × ATR
```

**SHORT 持仓**：
```
新止损 = lowest_price + trail_distance_atr × ATR

触发移动条件:
  上次计算时的lowest_price - lowest_price >= trail_step_atr × ATR
```

### 4. 实现方式

**本地计算 + 交易所执行**：
- 大部分交易所不支持原生 Trailing Stop（或实现不一致）
- ProtectionEngine 本地计算移动位置
- 通过修改交易所止损单执行

```
ProtectionEngine 计算新止损价
       ↓
发布 ModifyStopEvent(new_price)
       ↓
ExecutionEngine 调用 exchange.modify_order()
       ↓
交易所止损单价格更新
```

### 5. 状态数据

```python
trailing: {
    "activated": bool,           # 是否已激活
    "extreme_price": Decimal,    # LONG: 最高价 / SHORT: 最低价
    "current_stop": Decimal,     # 当前止损价
    "last_update_at": timestamp  # 上次更新时间
}
```

### 6. 边界条件

- **止损只能向有利方向移动**：防止因价格波动导致止损回退
- **激活后不可关闭**：一旦激活移动止损，除非平仓否则持续生效
- **ATR 使用当前值**：每次计算使用最新的 ATR 值

## 替代方案

| 方案 | 描述 | 放弃原因 |
|------|------|----------|
| 固定百分比 | 保持距离当前价 X% | 不适应波动变化 |
| 固定点数 | 保持距离当前价 N 点 | 不同品种差异大 |
| 交易所原生 | 使用交易所 Trailing Stop | 各交易所实现不一致 |
| 阶梯式 | 盈利达到 X 时，止损移动到 Y | 不够灵活，需要预设多级 |

## 后果

**好处：**
- 自动适应市场波动
- 在趋势行情中锁定利润
- 参数可配置，策略可调整

**代价：**
- 需要实时计算 ATR
- 需要监控价格变化
- 频繁修改止损单可能增加 API 调用

## 影响的模块

- ProtectionEngine（移动止损计算）
- ExecutionEngine（修改止损单）
- SignalEngine（提供 ATR 值）
- Cache（存储 extreme_price）

## 相关 ADR

- [ADR-015: ProtectionEngine 设计](./015-protection-engine.md)
