# ADR-014: Cache 层架构设计

## 元信息

| 项目 | 内容 |
|------|------|
| 状态 | 已采纳 |
| 日期 | 2025-12-05 |
| 版本 | 1.0 |

## 背景

Z-Trade 采用多进程架构，各引擎（DataEngine、SignalEngine、RiskEngine、ExecutionEngine、ProtectionEngine）运行在独立进程中，需要共享数据：

- **行情数据**：K 线、最新价格、成交量
- **状态数据**：持仓、订单、账户余额
- **指标数据**：ATR、MA 等技术指标

在初始设计中发现以下问题：

| 问题 | 影响 |
|------|------|
| 状态数据无清理机制 | 持仓/订单数据无限增长，内存泄漏 |
| 行情数据无新鲜度校验 | 可能基于过期数据做交易决策 |
| 本地缓存与 Redis 一致性未定义 | 数据不一致导致决策错误 |
| 故障降级策略不完整 | Redis 故障时系统行为不确定 |

## 决策

### 1. 两级缓存架构

```
┌─────────────────────────────────────────┐
│              Cache Layer                │
│  ┌─────────┐                            │
│  │L1 Local │ 进程内存，热点数据，< 0.1ms │
│  │  Cache  │                            │
│  └────┬────┘                            │
│       │                                 │
│       ▼                                 │
│  ┌─────────┐                            │
│  │L2 Redis │ 跨进程共享，全量数据，< 5ms │
│  └─────────┘                            │
└─────────────────────────────────────────┘
```

### 2. 数据分类与 TTL 策略

| 类型 | TTL | 清理触发 |
|------|-----|----------|
| 行情数据 | 60s | 自动过期 |
| 持仓数据 | 业务管理 | 关闭后 24h |
| 订单数据 | 业务管理 | 终态后 7d |
| 指标数据 | 300s | 自动过期 |

**关键决策**：状态数据采用业务事件驱动清理，而非固定 TTL
- 原因：持仓/订单不能因 TTL 过期而丢失
- 方案：通过 PositionEvent/OrderEvent 触发 EXPIREAT

### 3. 数据新鲜度校验

所有行情数据必须携带 timestamp 元数据：

```python
@dataclass
class CachedData:
    value: Any
    timestamp: int       # 数据产生时间
    max_age_ms: int      # 最大有效期
    
    def is_fresh(self) -> bool:
        return (now_ms() - self.timestamp) < self.max_age_ms
```

读取时校验：
- 新鲜 → 正常使用
- 过期 + 关键决策（开仓）→ 拒绝
- 过期 + 非关键决策 → 使用但记录 WARN

### 4. 本地缓存与 Redis 一致性

**写入**：先 Redis 后本地
- Redis 成功 → 更新本地
- Redis 失败 → 本地标记 dirty，异步重试

**读取**：本地优先，Redis 兜底
- 本地命中且未过期 → 返回
- 本地未命中 → 读取 Redis → 更新本地
- Redis 失败 → 返回本地 stale 数据（如果存在）

### 5. 故障降级策略

| 场景 | 交易行为 |
|------|----------|
| Redis 正常 | 正常 |
| Redis 短暂不可用 (<30s) | 禁止新开仓，允许平仓 |
| Redis 持续不可用 (>30s) | 禁止所有交易，仅监控 |

**核心原则**：保护优先于交易。平仓始终允许。

### 6. Key 命名规范

```
格式: {domain}:{exchange}:{symbol}:{type}:{identifier}

示例:
candle:binance:BTCUSDT:1h:latest
position:binance:BTCUSDT:long:abc123
order:binance:BTCUSDT:stop:xyz789
```

## 替代方案

| 方案 | 描述 | 放弃原因 |
|------|------|----------|
| 纯 Redis | 不使用本地缓存 | 热点数据延迟过高 |
| 纯内存 | 不使用 Redis | 进程间无法共享，宕机丢失状态 |
| 固定 TTL | 所有数据使用固定过期时间 | 状态数据可能被误删 |

## 后果

**好处：**
- 热点数据读取延迟 < 1ms
- 状态数据有生命周期，自动清理
- Redis 故障时有明确降级策略
- 数据新鲜度可验证

**代价：**
- 需要维护两级缓存一致性
- 需要处理 stale 数据读取场景

## 影响的模块

- CacheLayer（新增）
- DataEngine（写入行情）
- ExecutionEngine（写入状态）
- SignalEngine（读取行情/指标）
- RiskEngine（读取状态）
- ProtectionEngine（读取价格）
