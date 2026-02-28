# ADR-013: 异常处理机制

## 元信息

| 项目 | 内容 |
|------|------|
| 状态 | 已采纳 |
| 日期 | 2025-12-04 |
| 版本 | 1.0 |

## 背景

系统运行中会遇到各种异常：
- 网络连接断开
- API 调用失败
- 业务逻辑错误

需要解决：
- 错误如何分类
- 各层如何处理异常
- 重试策略如何设计
- 连接异常如何影响节点状态
- 告警如何触发和传递

## 决策

### 错误分类（3 类）

| 类型 | 示例 | 处理方式 |
|------|------|----------|
| RETRYABLE | 网络超时、限频、5xx | 发生处自动重试 |
| NON_RETRYABLE | 余额不足、参数错误 | 记录日志 + 发布事件 |
| FATAL | API Key 无效、IP 被封 | 停止进程 + CRITICAL 告警 |

### 各层异常处理职责

**连接层 (ConnectionManager)：**

| 连接类型 | 异常 | 处理 |
|----------|------|------|
| 行情 WebSocket | 断开 | 指数退避重连 |
| 私有 WebSocket | 断开 | 指数退避重连（更高优先级） |
| REST API | 网络超时 | 重试 3 次 |
| REST API | 限频 (429) | 等待 Retry-After 后重试 |
| REST API | API Key 无效 | FATAL，停止进程 |
| Redis | 断开 | 指数退避重连 |

**通信层 (Adapter / MessageBus)：**
- 限频 (429)：等待后重试
- 服务器错误 (5xx)：重试 3 次
- 请求参数错误 (4xx)：不重试，上报业务层

**业务层 (各 Engine)：**
- 由各 Engine 自行定义处理规则
- 收到 NON_RETRYABLE 事件后自行决定响应

### 重试策略

```
公式: delay = min(base × 2^attempt, max_delay) + jitter
jitter: 0-500ms 随机值
```

| 场景 | base | max_delay | max_retries |
|------|------|-----------|-------------|
| 私有 WebSocket | 1s | 30s | ∞ |
| 行情 WebSocket | 1s | 60s | ∞ |
| Redis | 1s | 30s | ∞ |
| REST API | 1s | 10s | 3 |
| 订单提交 | 1s | 5s | 3 |

幂等性：订单使用 client_order_id

### DEGRADED 状态规则

**触发条件（任一满足）：**
- 行情 WebSocket 断开 > 5 分钟
- 私有 WebSocket 断开 > 2 分钟
- K 线数据缺失 > 5 分钟
- REST API 连续失败 > 3 次

**允许操作：**
- ✗ 生成新信号
- ✓ 跟踪现有订单
- ✓ 触发止损
- ✓ 响应手动命令

**退出条件（全部满足）：**
- 所有连接恢复
- 数据补全完成

**超时升级：**
- DEGRADED > 30 分钟 → FAILED + CRITICAL 告警

### 告警机制

**告警级别：**
- INFO: 连接恢复、状态变更
- WARNING: 进入 DEGRADED、连接断开 > 1 分钟
- ERROR: 重试失败、订单失败
- CRITICAL: 进入 FAILED、FATAL 错误

**告警规则：**
- 异常发生：立即告警
- 异常持续：每 5 分钟重复（含持续时长）
- 异常恢复：立即告警（恢复通知）

**告警通道：**
- Redis Pub/Sub → WebAPI → 前端 WebSocket
- Webhook 外发 (ERROR+)

### 监控指标

```
state:{exchange}.connections = {
  market_ws: "connected",
  private_ws: "connected",
  rest_api: "ok",
  redis: "connected"
}

state:{exchange}.errors = {
  last_error: "timeout",
  last_error_at: 1701676800,
  retry_count: 2
}

state:{exchange}.degraded_since = null
```

## 替代方案

| 方案 | 描述 | 放弃原因 |
|------|------|----------|
| 4 级错误分类 | Level 1-4 按严重程度分 | 按处理方式分更清晰 |
| 集中式恢复协调器 | 统一协调所有恢复流程 | v7 架构中各引擎平等，无协调者 |
| 固定间隔重试 | 失败后固定间隔重试 | 可能加剧瞬时故障 |

## 后果

**好处：**
- 分层处理，职责清晰
- DEGRADED 状态保护现有订单
- 告警及时且不重复
- 监控指标可观测

**代价：**
- 各引擎需实现 NON_RETRYABLE 事件响应
- DEGRADED 状态增加状态机复杂度

## 影响的模块

- ConnectionManager（重连逻辑）
- 各 Engine（NON_RETRYABLE 事件响应）
- WebAPI（告警汇总、监控展示）
- ADR-012（状态机扩展 DEGRADED）

## 相关 ADR

- [ADR-012: 进程生命周期管理](012-process-lifecycle.md)
