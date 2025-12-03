# ADR-003: Redis 四种数据流

## 元信息

| 项目 | 内容 |
|------|------|
| 状态 | 已采纳 |
| 日期 | 2025-12-03 |
| 版本 | 1.0 |

## 背景

多进程架构下，WebAPI 和 Trading Node 之间需要通信：
- WebAPI 需要读取各 Node 的状态
- WebAPI 需要向 Node 发送命令
- Node 需要推送实时事件给 WebAPI
- 配置变更需要通知到各 Node

## 决策

定义四种数据流，通过 Redis 不同机制实现：

| 流向 | 方向 | Redis 机制 | Key 前缀 |
|------|------|------------|----------|
| 状态上报 | Node → WebAPI | KV (SET/GET) | `state:` |
| 命令下发 | WebAPI → Node | List (LPUSH/BRPOP) | `cmd:` |
| 配置同步 | WebAPI → Node | KV + Pub/Sub | `config:` |
| 事件广播 | Node → WebAPI | Pub/Sub | `pub:` |

**Key 规范：**

```
# 状态
state:{exchange}:position:{symbol}
state:{exchange}:account
state:{exchange}:orders

# 命令
cmd:{exchange}           # 命令队列
cmd_result:{cmd_id}      # 命令结果

# 配置
config:risk
config:strategy:{name}
config:{exchange}:trading

# 事件
pub:{exchange}:order
pub:{exchange}:trade
pub:{exchange}:alert
```

## 替代方案

| 方案 | 描述 | 放弃原因 |
|------|------|----------|
| 全部用 Pub/Sub | 所有通信都用发布订阅 | 无法保证命令送达，无法查询历史状态 |
| 全部用 List | 所有通信都用队列 | 状态查询效率低，不适合广播 |
| gRPC | 进程间直接 RPC 调用 | 增加复杂度，需要服务发现 |

## 后果

**好处：**
- 职责清晰，每种流向有明确机制
- Key 前缀便于管理和调试
- 充分利用 Redis 特性

**代价：**
- 需要维护 Key 命名规范
- 需要处理 Redis 连接异常

## 影响的模块

- StateManager（状态上报）
- CommandHandler（命令下发）
- WebAPI（配置同步、事件订阅）
