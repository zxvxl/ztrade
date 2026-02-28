# ADR-012: 进程生命周期管理

## 元信息

| 项目 | 内容 |
|------|------|
| 状态 | 已采纳 |
| 日期 | 2025-12-04 |
| 版本 | 1.1 |

## 背景

系统由多个独立进程组成：
- WebAPI（1 个）
- Trading Node（每交易所 1 个）
- Redis（1 个）

需要解决：
- 进程启动顺序和依赖
- 进程状态定义和转换
- 优雅启动和停止
- 健康检查机制
- 故障重启策略

## 决策

### 进程状态（6 个）

```
STARTING → RUNNING ←──→ DEGRADED
              │              │
              ▼              │
          STOPPING ──→ STOPPED
              │
              └─────→ FAILED
```

| 状态 | 说明 |
|------|------|
| STARTING | 启动中 |
| RUNNING | 正常运行 |
| DEGRADED | 降级运行（连接异常，仅跟踪现有订单） |
| STOPPING | 停止中 |
| STOPPED | 已停止 |
| FAILED | 故障 |

> DEGRADED 状态详见 [ADR-013: 异常处理机制](013-error-handling.md)

### 启动依赖顺序

```
Redis → Trading Node(s) → WebAPI → Frontend
```

### Trading Node 启动流程

| 步骤 | 内容 | 失败处理 |
|------|------|----------|
| 1 | 加载配置 | exit(2)，不重启 |
| 2 | 连接 Redis | 重试 3 次 → exit(1) |
| 3 | 连接交易所 | 重试 3 次 → exit(1) |
| 4 | 初始化引擎（按顺序） | exit(1) |
| 5 | 注册 CommandHandler | - |
| 6 | 状态 → RUNNING | - |

引擎初始化顺序：MessageBus → DataEngine → Portfolio → RiskEngine → SignalEngine → ExecutionEngine

### Trading Node 停止流程

| 步骤 | 内容 | 超时 |
|------|------|------|
| 1 | 状态 → STOPPING | - |
| 2 | 停止引擎（逆序） | 每引擎 5s |
| 3 | 关闭交易所连接 | 5s |
| 4 | 关闭 Redis 连接 | 2s |
| 5 | 状态 → STOPPED | - |
| 6 | exit(0) | - |

总超时 45s，超时强制 exit(1)

### 退出码约定

| 退出码 | 含义 | 进程管理器行为 |
|--------|------|---------------|
| 0 | 正常停止 | 不重启 |
| 1 | 可重试失败 | 自动重启 |
| 2 | 配置错误 | 不重启 |

### 健康检查机制

**心跳（被动）：**
- Node 每 10s 更新 `state:{exchange}.heartbeat`
- WebAPI 每 15s 检查

**PING/PONG（主动）：**
- 心跳超时 30s 后，WebAPI 发送 PING 命令
- Node 回复 PONG
- 5s 内无 PONG → 判定 DEAD

### 进程控制方式

| 操作 | 方式 |
|------|------|
| 启动 | 进程管理器 (Docker/Supervisor) |
| 停止 | Redis SHUTDOWN 命令 → exit(0) |
| 重启 | Redis RESTART 命令 → exit(1) → 自动拉起 |

## 替代方案

| 方案 | 描述 | 放弃原因 |
|------|------|----------|
| WebAPI 直接管理进程 | WebAPI 调用 Docker/Supervisor API | 强耦合部署方式 |
| 无状态机 | 不定义进程状态 | 难以监控和调试 |
| 固定间隔重试 | 失败后固定间隔重启 | 可能加剧瞬时故障 |

## 后果

**好处：**
- 进程状态清晰，便于监控
- 启停流程有序，避免数据丢失
- 健康检查及时发现故障
- 退出码约定便于自动化运维

**代价：**
- 需要配置进程管理器
- 健康检查增加少量开销

## 影响的模块

- WebAPI（健康检查、进程控制命令）
- Trading Node（状态管理、启停流程）
- 运维部署（进程管理器配置）
