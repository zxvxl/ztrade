# ADR-005: Webhook 信号路由机制

## 元信息

| 项目 | 内容 |
|------|------|
| 状态 | 已采纳 |
| 日期 | 2025-12-03 |
| 版本 | 1.0 |

## 背景

TradingView 等外部信号源通过 Webhook 发送交易信号。信号中包含交易对（如 BTCUSDT），需要路由到正确的 Trading Node。

问题：
- 不同交易所可能使用相同的交易对名称
- 需要灵活配置路由规则

## 决策

WebAPI 接收 Webhook 后，根据配置文件路由到对应的 Trading Node：

**路由流程：**
```
Webhook → WebAPI → 查路由表 → LPUSH cmd:{exchange} → Trading Node
```

**路由配置：**
```yaml
# config/webhook_routes.yaml
routes:
  - symbols: ["BTCUSDT", "ETHUSDT"]
    exchange: binance
  - symbols: ["BTC-USDT", "ETH-USDT"]
    exchange: okx
  - symbols: ["BTCUSDT", "ETHUSDT"]
    exchange: bybit
    prefix: "BYBIT_"
```

**路由规则：**
1. 根据 symbol 匹配 exchange
2. 如果多个 exchange 匹配，使用 prefix 区分
3. 无匹配则拒绝信号

## 替代方案

| 方案 | 描述 | 放弃原因 |
|------|------|----------|
| 信号中指定 exchange | 要求信号源发送 exchange 字段 | TradingView 不支持自定义字段 |
| 每个 exchange 独立 Webhook 端点 | `/webhook/binance`、`/webhook/okx` | 不够灵活，增加配置复杂度 |

## 后果

**好处：**
- 路由逻辑集中，易于维护
- 支持同名交易对的区分
- 配置灵活

**代价：**
- 需要维护路由配置
- 配置错误可能导致信号发送到错误的 Node

## 影响的模块

- WebAPI（Webhook 接收和路由）
- Trading Node（CommandHandler 处理 SIGNAL 命令）
