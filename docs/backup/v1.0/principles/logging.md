# 日志规范

## 日志级别

| 级别 | 用途 | 示例 |
|------|------|------|
| DEBUG | 调试信息，生产环境关闭 | 事件详情、变量值 |
| INFO | 正常运行信息 | 订单成交、持仓变化、启动完成 |
| WARNING | 需要注意但不影响运行 | 连续亏损、小数据差异、连接恢复 |
| ERROR | 错误但系统可继续运行 | 订单失败、连接中断、重试失败 |
| CRITICAL | 严重错误，需要人工介入 | HALTED 触发、API 失效、大数据差异 |

## 日志格式

### 结构

```
{timestamp} | {level} | {module} | {message} | {extra}
```

### 示例

```
2025-12-03 10:30:15.123 | INFO  | ExecutionEngine | Order filled | order_id=123 symbol=BTCUSDT qty=0.1 price=50000
2025-12-03 10:30:16.456 | ERROR | ConnectionManager | WebSocket disconnected | exchange=binance reason=timeout
```

## 日志文件

### 目录结构

```
logs/
├── webapi.log           # WebAPI 日志
├── webapi.json          # WebAPI JSON 格式（WARNING+）
├── binance.log          # Binance Node 日志
├── binance.json         # Binance Node JSON 格式
├── okx.log              # OKX Node 日志
└── ...
```

### 轮转策略

| 配置项 | 值 |
|--------|------|
| 单文件大小 | 100MB |
| 保留时间 | 30 天 |
| 压缩 | 是 |

## 关键日志点

### 必须记录 INFO

| 场景 | 内容 |
|------|------|
| 系统启动 | 配置加载、连接建立、预热完成 |
| 订单生命周期 | 信号生成、风控通过、订单提交、订单成交 |
| 持仓变化 | 开仓、平仓、止损触发 |
| 配置变更 | 风控参数、策略参数 |

### 必须记录 WARNING

| 场景 | 内容 |
|------|------|
| 风控拒绝 | 信号被拒原因 |
| 数据异常 | K 线缺失、数据差异 |
| 重试成功 | 重试次数、最终结果 |

### 必须记录 ERROR

| 场景 | 内容 |
|------|------|
| 订单失败 | 失败原因、重试结果 |
| 连接断开 | 断开原因、重连状态 |

### 必须记录 CRITICAL

| 场景 | 内容 |
|------|------|
| 系统停止 | 停止原因 |
| 风控熔断 | 触发条件、当前状态 |
| 数据大差异 | 差异详情 |

## 敏感信息

### 禁止记录

- API Key / Secret
- 完整的签名字符串
- 用户密码

### 脱敏处理

| 原始 | 脱敏后 |
|------|--------|
| `api_key=abc123def456` | `api_key=abc***456` |
