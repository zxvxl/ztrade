# 模块 ⑧ CommandHandler — 可执行技术方案

**模块编号**: M08
**依赖**: M01（CacheKey, Enums, node_id, CommandType）, M05（ExecutionEngine）, M03（SignalEngine）
**被依赖**: M09 WebAPI (POST /command)
**预估工时**: 3-4h
**涉及文件**: 2 个修改 + 1 个新增

---

## 1. 模块在系统中的位置

```
┌──────────────────────────────────────────────────────────────────────────┐
│                           TradingNode                                    │
│                                                                          │
│  ┌────────────────────────────────────────────────────────────┐          │
│  │                    WebAPI (M09)                             │          │
│  │  POST /api/v1/command                                      │          │
│  │    → RPUSH cmd:{node_id} '{"type":"CLOSE_POSITION",...}'   │          │
│  └────────────────────────────────────┬───────────────────────┘          │
│                                       │ Redis LIST                       │
│                                       ▼                                  │
│  ┌════════════════════════════════════════════════════════════════════┐   │
│  ║                    M08 CommandHandler                              ║   │
│  ║                                                                   ║   │
│  ║  ┌──────────────┐  ┌────────────────┐  ┌─────────────────────┐   ║   │
│  ║  │ BLPOP Loop   │  │ Dispatcher     │  │ Audit Logger        │   ║   │
│  ║  │ (cmd thread) │─▶│ (type→handler) │─▶│ (JSONL file)        │   ║   │
│  ║  └──────────────┘  └───────┬────────┘  └─────────────────────┘   ║   │
│  ║                            │                                      ║   │
│  ║           ┌────────────────┼────────────────────┐                ║   │
│  ║           ▼                ▼                    ▼                 ║   │
│  ║   ┌──────────────┐ ┌──────────────┐ ┌──────────────────────┐    ║   │
│  ║   │ Node Control │ │ Exec Control │ │ Signal Control       │    ║   │
│  ║   │ SHUTDOWN     │ │ CLOSE_POS    │ │ PAUSE/RESUME         │    ║   │
│  ║   │ RESTART      │ │              │ │ STOP_STRATEGY        │    ║   │
│  ║   │ PING         │ │              │ │                      │    ║   │
│  ║   └──────┬───────┘ └──────┬───────┘ └──────────┬───────────┘    ║   │
│  ╚══════════╪════════════════╪════════════════════╪═════════════════╝   │
│             ▼                ▼                    ▼                      │
│  ┌───────────────┐  ┌────────────────┐  ┌──────────────────┐           │
│  │ TradingNode   │  │ ExecutionEng   │  │ SignalEngine     │           │
│  │ stop()/exit() │  │ close_position │  │ pause()/resume() │           │
│  └───────────────┘  │ (M05)          │  │ stop_strategy()  │           │
│                     └────────────────┘  │ (M03)            │           │
│                                         └──────────────────┘           │
│                                                                         │
│  ┌──────────────────────────────────────────────────────────┐           │
│  │ Redis                                                     │           │
│  │  cmd:{node_id}        LIST    ← WebAPI RPUSH             │           │
│  │  cmd:{node_id}:reply  LIST    → WebAPI BLPOP (PONG 等)   │           │
│  └──────────────────────────────────────────────────────────┘           │
└──────────────────────────────────────────────────────────────────────────┘
```

**职责边界**:
- 监听 Redis `cmd:{node_id}` LIST 队列（BLPOP 模式, 1s 超时轮询）
- 解析 JSON 命令 → 分发到已注册的 handler 回调
- 记录操作审计日志（actor, reason → JSONL 文件）
- 回复 PING（PONG 写入 `cmd:{node_id}:reply`）
- 支持无 Redis 模式（直接 inject 命令, 用于测试/回测）

**不负责**:
- 命令的业务逻辑（由各 Engine 的回调实现）
- Redis 连接管理（由 TradingNode 注入）
- 命令权限控制（由 WebAPI 中间件处理, M09 范畴）

---

## 2. 命令格式与类型

### 2.1 命令 JSON 格式

```json
{
    "type": "CLOSE_POSITION",
    "payload": {
        "instrument_id": "BTCUSDT",
        "strategy_id": "macro_btc"
    },
    "reason": "Daily loss limit approached, reducing exposure",
    "actor": "user",
    "request_id": "req-abc123",
    "ts": 1740481920000
}
```

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `type` | string | 是 | CommandType 枚举值 (大写) |
| `payload` | object | 否 | 命令参数 (各命令不同) |
| `reason` | string | 否 | 操作原因 (审计日志用) |
| `actor` | string | 否 | 发起者: "user" / "ai" / "system" (默认 "system") |
| `request_id` | string | 否 | 请求追踪 ID (PING/回复用) |
| `ts` | int | 否 | 发送时间戳 ms (审计用) |

### 2.2 CommandType 枚举（M01 已定义）

| 命令 | 说明 | 需要 payload | 引擎依赖 |
|------|------|-------------|---------|
| `SHUTDOWN` | 优雅关闭节点 | 否 | TradingNode.stop() |
| `RESTART` | 重启节点 (exit 1) | 否 | sys.exit(1) |
| `PAUSE` | 暂停信号生成 | 否 | SignalEngine.pause() |
| `RESUME` | 恢复信号生成 | 否 | SignalEngine.resume() |
| `PING` | 健康检查 | 否 (request_id 可选) | 回复 PONG |
| `CLOSE_POSITION` | 手动平仓 | `{instrument_id, strategy_id?}` | ExecutionEngine.close_position() |
| `STOP_STRATEGY` | 停止策略 | `{strategy_id}` | SignalEngine.stop_strategy() |

### 2.3 各命令 payload 规格

**CLOSE_POSITION**:
```json
{
    "type": "CLOSE_POSITION",
    "payload": {
        "instrument_id": "BTCUSDT",
        "strategy_id": "macro_btc"
    },
    "reason": "manual close by trader",
    "actor": "user"
}
```

**STOP_STRATEGY**:
```json
{
    "type": "STOP_STRATEGY",
    "payload": {
        "strategy_id": "macro_btc"
    },
    "reason": "strategy underperforming",
    "actor": "ai"
}
```

**PING**:
```json
{
    "type": "PING",
    "request_id": "health-check-001"
}
```

**PONG (回复)**:
```json
{
    "type": "PONG",
    "node_id": "binance_live",
    "request_id": "health-check-001",
    "state": "RUNNING",
    "ts": 1740481920500
}
```

---

## 3. 业务流程

### 3.1 命令消费循环

```
TradingNode._cmd_loop()  [daemon thread: commands-{exchange}]
  │
  while self._running:
  │
  ├─ CommandHandler.poll_blocking(timeout_s=1)
  │   │
  │   ├─ Redis 可用:
  │   │   └─ BLPOP cmd:{node_id} 1   ← 阻塞 1 秒
  │   │       ├─ 收到数据 → json.loads(raw) → cmd dict
  │   │       └─ 超时 → return None
  │   │
  │   ├─ Redis 不可用 (backtest/test):
  │   │   └─ 检查 self._injected 队列 → pop(0)
  │   │
  │   └─ cmd dict → _dispatch(cmd)
  │
  └─ 异常 → logger.error → sleep(1) → 继续循环
```

### 3.2 命令分发流程

```
_dispatch(cmd: dict)
  │
  ├─ cmd_type = cmd.get("type", "").upper()
  │
  ├─ 审计日志: _audit_log(cmd_type, cmd)                    ← 新增
  │
  ├─ handlers = self._handlers.get(cmd_type, [])
  │   ├─ 无 handler → WARNING "no handler for {type}"
  │   └─ 有 handler → 按注册顺序逐一调用
  │       │
  │       ├─ handler(cmd) 成功 → logger.info
  │       └─ handler(cmd) 异常 → logger.error (不中断其他 handler)
  │
  ├─ cmd_type == "PING" → _send_pong(request_id)
  │
  └─ 回复结果到 cmd:{node_id}:reply (可选)
```

### 3.3 延迟注入模式

```
问题: CommandHandler 在 TradingNode._stage4_init_engines() 中初始化,
      但 CLOSE_POSITION 需要 ExecutionEngine 引用,
      STOP_STRATEGY 需要 SignalEngine 引用。
      这些引擎在 CommandHandler 之后初始化。

解决: 延迟注入 (setter injection)

TradingNode._stage4_init_engines():
  │
  ├─ self._command_handler = CommandHandler(node_id=..., redis_client=...)
  │
  ├─ ... 初始化各 Engine ...
  │
  ├─ self._execution_engine = ExecutionEngine(...)
  ├─ self._signal_engine = SignalEngine(...)
  │
  └─ self._register_commands()
      │
      ├─ handler.register("SHUTDOWN", self._cmd_shutdown)
      ├─ handler.register("RESTART", self._cmd_restart)
      ├─ handler.register("PAUSE", self._cmd_pause)
      ├─ handler.register("RESUME", self._cmd_resume)
      ├─ handler.register("CLOSE_POSITION", self._cmd_close_position)
      └─ handler.register("STOP_STRATEGY", self._cmd_stop_strategy)

关键: 命令处理函数是 TradingNode 的方法 (闭包捕获 self),
      通过 self._execution_engine / self._signal_engine 访问引擎。
      不需要直接注入到 CommandHandler。
```

---

## 4. Redis 数据结构

### 4.1 命令队列

| Key 模式 | 类型 | TTL | 写入方 | 读取方 |
|----------|------|-----|--------|--------|
| `cmd:{node_id}` | LIST | 无 | WebAPI RPUSH | CommandHandler BLPOP |
| `cmd:{node_id}:reply` | LIST | 无 | CommandHandler RPUSH | WebAPI BLPOP |

### 4.2 队列使用模式

```
WebAPI (producer)                CommandHandler (consumer)
  │                                │
  ├─ RPUSH cmd:binance_live        │
  │   '{"type":"PING",...}'        │
  │                                ├─ BLPOP cmd:binance_live 1
  │                                │   → 收到 {"type":"PING",...}
  │                                │
  │                                ├─ 处理 PING → 生成 PONG
  │                                │
  │                                └─ RPUSH cmd:binance_live:reply
  │                                    '{"type":"PONG",...}'
  ├─ BLPOP cmd:binance_live:reply  │
  │   → 收到 PONG                  │
  └─ 返回给 WebAPI 调用方          │
```

### 4.3 队列安全性

- **原子性**: RPUSH/BLPOP 是 Redis 原子操作，不会丢消息
- **顺序性**: LIST 保证 FIFO，命令按发送顺序处理
- **无 ACK**: 消费后即删除（BLPOP），无重投递。如需可靠性用 BRPOPLPUSH (v2)
- **积压**: 节点离线期间命令会积压在 LIST 中，重启后按序消费

---

## 5. 操作审计日志

### 5.1 审计日志格式

```jsonl
{"ts":1740481920000,"ts_iso":"2025-02-25T10:32:00Z","event_type":"COMMAND","data":{"command_type":"CLOSE_POSITION","actor":"user","reason":"manual close","node_id":"binance_live","payload":{"instrument_id":"BTCUSDT"},"result":"success"}}
{"ts":1740481925000,"ts_iso":"2025-02-25T10:32:05Z","event_type":"COMMAND","data":{"command_type":"SHUTDOWN","actor":"user","reason":"maintenance","node_id":"binance_live","payload":{},"result":"success"}}
```

### 5.2 审计日志路径

```
data/audit_logs/commands_{node_id}.jsonl
  └─ data/audit_logs/commands_binance_live.jsonl
```

与 M01 `constants.py` 中的 `AUDIT_LOG_DIR = "data/audit_logs"` 一致。

### 5.3 审计日志实现

```python
# ztrade/infra/command_handler.py — 新增审计日志

import json
import time
from pathlib import Path

class CommandHandler:
    def __init__(self, node_id: str, redis_client=None) -> None:
        # ... 现有代码 ...
        self._node_id = node_id

        # 审计日志
        audit_dir = Path("data/audit_logs")
        audit_dir.mkdir(parents=True, exist_ok=True)
        self._audit_path = audit_dir / f"commands_{node_id}.jsonl"

    def _audit_log(self, cmd_type: str, cmd: dict, result: str = "success") -> None:
        """记录命令审计日志到 JSONL 文件。"""
        record = {
            "ts": int(time.time() * 1000),
            "ts_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "event_type": "COMMAND",
            "data": {
                "command_type": cmd_type,
                "actor": cmd.get("actor", "system"),
                "reason": cmd.get("reason", ""),
                "node_id": self._node_id,
                "payload": cmd.get("payload", {}),
                "request_id": cmd.get("request_id", ""),
                "result": result,
            },
        }
        try:
            with open(self._audit_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, default=str) + "\n")
        except Exception:
            logger.warning("Failed to write audit log", exc_info=True)
```

---

## 6. 代码框架

### 6.1 CommandHandler 改造（核心变更）

**当前代码**: `ztrade/infra/command_handler.py`
**目标**: exchange→node_id, CacheKey 统一, 审计日志, PONG 增强

```python
# ztrade/infra/command_handler.py — 改造后

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Callable, Optional

from ztrade.infra.cache import CacheKey

logger = logging.getLogger(__name__)

# Supported command types (string constants for backward compat)
CMD_SHUTDOWN = "SHUTDOWN"
CMD_RESTART = "RESTART"
CMD_PAUSE = "PAUSE"
CMD_RESUME = "RESUME"
CMD_PING = "PING"
CMD_CLOSE_POSITION = "CLOSE_POSITION"      # ← 新增
CMD_STOP_STRATEGY = "STOP_STRATEGY"        # ← 新增

_BLPOP_TIMEOUT_S = 1


class CommandHandler:
    """命令队列监听与分发。

    改动点 (vs 现有代码):
    1. 构造参数 exchange → node_id
    2. Redis key 通过 CacheKey.cmd() / CacheKey.cmd_reply() 生成
    3. 新增操作审计日志 (_audit_log)
    4. PONG 回复增加 node_id 和 state 字段
    5. 新增 CMD_CLOSE_POSITION / CMD_STOP_STRATEGY 常量
    """

    def __init__(self, node_id: str, redis_client: Optional[Any] = None) -> None:
        self._node_id = node_id                               # 原: self._exchange
        self._redis = redis_client
        self._key = CacheKey.cmd(node_id)                     # 原: _CMD_KEY_TEMPLATE
        self._reply_key = CacheKey.cmd_reply(node_id)         # 原: _REPLY_KEY_TEMPLATE
        self._handlers: dict[str, list[Callable]] = {}
        self._injected: list[dict] = []

        # 审计日志
        audit_dir = Path("data/audit_logs")
        audit_dir.mkdir(parents=True, exist_ok=True)
        self._audit_path = audit_dir / f"commands_{node_id}.jsonl"

    # ---- Handler registration ----

    def register(self, command_type: str, handler: Callable) -> None:
        """注册命令处理器。支持同一命令多个处理器（按注册顺序调用）。"""
        if command_type not in self._handlers:
            self._handlers[command_type] = []
        self._handlers[command_type].append(handler)
        logger.debug("Registered handler for command '%s'", command_type)

    # ---- Polling ----

    def poll(self) -> Optional[dict]:
        """非阻塞检查并分发一条命令。"""
        cmd = self._dequeue()
        if cmd:
            self._dispatch(cmd)
        return cmd

    def poll_blocking(self, timeout_s: int = _BLPOP_TIMEOUT_S) -> Optional[dict]:
        """阻塞等待一条命令（最长 timeout_s 秒）。"""
        if self._redis is None:
            return self.poll()
        try:
            result = self._redis.blpop(self._key, timeout=timeout_s)
            if result is None:
                return None
            _, raw = result
            cmd = json.loads(raw)
            self._dispatch(cmd)
            return cmd
        except Exception:
            logger.error("CommandHandler: error in poll_blocking", exc_info=True)
            return None

    # ---- Test helpers ----

    def inject(self, command: dict) -> None:
        """注入命令（用于测试/无 Redis 模式）。"""
        self._injected.append(command)

    # ---- Internal ----

    def _dequeue(self) -> Optional[dict]:
        if self._injected:
            return self._injected.pop(0)
        if self._redis is None:
            return None
        try:
            raw = self._redis.lpop(self._key)
            if raw is None:
                return None
            return json.loads(raw)
        except Exception:
            logger.error("CommandHandler: failed to read from Redis", exc_info=True)
            return None

    def _dispatch(self, cmd: dict) -> None:
        cmd_type = cmd.get("type", "").upper()
        handlers = self._handlers.get(cmd_type, [])

        if not handlers:
            logger.warning("CommandHandler: no handler for '%s'", cmd_type)
            self._audit_log(cmd_type, cmd, result="no_handler")
            return

        logger.info(
            "Dispatching command: %s (actor=%s, reason=%s)",
            cmd_type,
            cmd.get("actor", "system"),
            cmd.get("reason", ""),
        )

        result = "success"
        for handler in handlers:
            try:
                handler(cmd)
            except Exception:
                result = "error"
                logger.error(
                    "CommandHandler: handler failed for '%s'",
                    cmd_type, exc_info=True,
                )

        # 审计日志
        self._audit_log(cmd_type, cmd, result=result)

        # Auto-reply PONG
        if cmd_type == CMD_PING:
            self._send_pong(cmd.get("request_id", ""))

    def _send_pong(self, request_id: str) -> None:
        """回复 PONG 到 reply 队列。"""
        if self._redis is None:
            return
        try:
            reply = json.dumps({
                "type": "PONG",
                "node_id": self._node_id,           # 原: "exchange"
                "request_id": request_id,
                "state": "RUNNING",                  # ← 新增 (v2 可动态读取)
                "ts": int(time.time() * 1000),       # ← 新增
            })
            self._redis.rpush(self._reply_key, reply)
        except Exception:
            logger.error("CommandHandler: failed to send PONG", exc_info=True)

    def _audit_log(self, cmd_type: str, cmd: dict, result: str = "success") -> None:
        """记录操作审计日志到 JSONL 文件。"""
        record = {
            "ts": int(time.time() * 1000),
            "ts_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "event_type": "COMMAND",
            "data": {
                "command_type": cmd_type,
                "actor": cmd.get("actor", "system"),
                "reason": cmd.get("reason", ""),
                "node_id": self._node_id,
                "payload": cmd.get("payload", {}),
                "request_id": cmd.get("request_id", ""),
                "result": result,
            },
        }
        try:
            with open(self._audit_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, default=str) + "\n")
        except Exception:
            logger.warning("Failed to write command audit log", exc_info=True)
```

### 6.2 TradingNode 命令注册改造

```python
# ztrade/trading_node/node.py — _register_commands() 改造

from ztrade.infra.command_handler import (
    CMD_PAUSE, CMD_RESUME, CMD_RESTART, CMD_SHUTDOWN,
    CMD_CLOSE_POSITION, CMD_STOP_STRATEGY,              # ← 新增
)

def _register_commands(self) -> None:
    # 现有命令
    self._command_handler.register(CMD_SHUTDOWN, self._cmd_shutdown)
    self._command_handler.register(CMD_RESTART, self._cmd_restart)
    self._command_handler.register(CMD_PAUSE, self._cmd_pause)
    self._command_handler.register(CMD_RESUME, self._cmd_resume)

    # 新增命令
    self._command_handler.register(CMD_CLOSE_POSITION, self._cmd_close_position)
    self._command_handler.register(CMD_STOP_STRATEGY, self._cmd_stop_strategy)

def _cmd_close_position(self, cmd: dict) -> None:
    """处理 CLOSE_POSITION 命令。"""
    payload = cmd.get("payload", cmd)  # 兼容: payload 嵌套或扁平
    instrument_id = payload.get("instrument_id", "")
    strategy_id = payload.get("strategy_id")
    reason = cmd.get("reason", "manual")

    if not instrument_id:
        logger.warning("CLOSE_POSITION: missing instrument_id")
        return

    if self._execution_engine:
        order_ids = self._execution_engine.close_position(
            instrument_id=instrument_id,
            strategy_id=strategy_id,
            reason=reason,
        )
        logger.info(
            "CLOSE_POSITION: %d orders created for %s (actor=%s)",
            len(order_ids), instrument_id, cmd.get("actor", "system"),
        )

def _cmd_stop_strategy(self, cmd: dict) -> None:
    """处理 STOP_STRATEGY 命令。"""
    payload = cmd.get("payload", cmd)
    strategy_id = payload.get("strategy_id", "")

    if not strategy_id:
        logger.warning("STOP_STRATEGY: missing strategy_id")
        return

    if self._signal_engine:
        # SignalEngine 需要实现 stop_strategy() 方法 (M03 范畴)
        if hasattr(self._signal_engine, "stop_strategy"):
            self._signal_engine.stop_strategy(strategy_id)
            logger.info(
                "STOP_STRATEGY: stopped %s (actor=%s)",
                strategy_id, cmd.get("actor", "system"),
            )
        else:
            logger.warning("SignalEngine does not support stop_strategy()")
```

### 6.3 CommandHandler 初始化改造

```python
# ztrade/trading_node/node.py — _stage4_init_engines 中 CommandHandler 初始化

# 当前代码:
#   self._command_handler = CommandHandler(
#       exchange=self._exchange,
#       redis_client=self._redis,
#   )

# 改为:
self._command_handler = CommandHandler(
    node_id=self._node_id,          # 原: exchange=self._exchange
    redis_client=self._redis,
)
```

---

## 7. 错误处理

### 7.1 命令解析失败

```
场景: Redis LIST 中的 JSON 格式错误

处理:
  json.loads(raw) 抛 JSONDecodeError
    → 在 poll_blocking/dequeue 的 try/except 中捕获
    → logger.error("CommandHandler: failed to read from Redis")
    → return None (丢弃该消息)
    → 不影响后续消息消费
```

### 7.2 Handler 异常

```
场景: CLOSE_POSITION handler 内部抛异常 (如 ExecutionEngine 故障)

处理:
  _dispatch() 中每个 handler 独立 try/except:
    → handler 异常不影响同一命令的其他 handler
    → logger.error + audit_log(result="error")
    → 不重试 (v1 策略: 命令是一次性的)
```

### 7.3 Redis 断开

```
场景: BLPOP 期间 Redis 连接断开

处理:
  poll_blocking() 内部 try/except:
    → logger.error("error in poll_blocking")
    → return None
  外层 _cmd_loop():
    → except → sleep(1) → 继续循环
    → Redis 恢复后自动重连 (redis-py 的 connection pool 自动处理)
```

### 7.4 命令超时处理

```
v1 方案: 不实现命令级别超时
  理由:
    - BLPOP timeout=1s 保证循环响应性
    - 命令处理通常 < 100ms (除 CLOSE_POSITION 中的 ThreadPool 提交)
    - CLOSE_POSITION 本身是异步的 (ThreadPool)，不阻塞命令循环

v2 方案 (暂不实现):
  - 命令 JSON 中添加 "timeout_ms" 字段
  - 超时后自动放弃并回复 timeout 错误
```

---

## 8. WebAPI 接口（M09 使用）

### 8.1 POST /api/v1/command

```python
# WebAPI 端实现 (M09 范畴, 此处仅定义接口约定)

@router.post("/api/v1/command")
async def send_command(body: CommandRequest):
    """发送命令到指定节点。

    Body:
        {
            "node_id": "binance_live",
            "type": "CLOSE_POSITION",
            "payload": {"instrument_id": "BTCUSDT"},
            "reason": "manual close",
            "actor": "user"
        }

    Response:
        {"status": "queued", "queue_length": 1}
    """
    redis = deps.get_redis()
    cmd_key = CacheKey.cmd(body.node_id)
    cmd_json = json.dumps({
        "type": body.type,
        "payload": body.payload or {},
        "reason": body.reason or "",
        "actor": body.actor or "user",
        "request_id": str(uuid.uuid4()),
        "ts": int(time.time() * 1000),
    })
    redis.rpush(cmd_key, cmd_json)
    queue_len = redis.llen(cmd_key)
    return {"status": "queued", "queue_length": queue_len}
```

### 8.2 GET /api/v1/command/ping

```python
@router.get("/api/v1/command/ping/{node_id}")
async def ping_node(node_id: str, timeout_s: int = 5):
    """发送 PING 并等待 PONG 回复。

    Response:
        {"status": "ok", "pong": {"node_id": "binance_live", "state": "RUNNING", ...}}
        或 {"status": "timeout"} (节点未响应)
    """
    redis = deps.get_redis()
    request_id = str(uuid.uuid4())
    cmd_key = CacheKey.cmd(node_id)
    reply_key = CacheKey.cmd_reply(node_id)

    redis.rpush(cmd_key, json.dumps({
        "type": "PING",
        "request_id": request_id,
    }))

    # BLPOP 等待回复
    result = redis.blpop(reply_key, timeout=timeout_s)
    if result is None:
        return {"status": "timeout"}

    _, raw = result
    pong = json.loads(raw)
    return {"status": "ok", "pong": pong}
```

---

## 9. 并发处理

### 9.1 单线程消费

```
CommandHandler 消费:
  单一 daemon thread (commands-{exchange})
    → poll_blocking() 是阻塞调用
    → 同一时间只处理一条命令
    → handler 回调在消费线程中同步执行
    → 无并发竞争问题

注意:
  CLOSE_POSITION handler 内部调用 ExecutionEngine.close_position()
    → close_position() 中的 ThreadPool.submit() 是异步的
    → handler 自身很快返回 (< 1ms)
    → 实际下单在 executor thread pool 中异步完成
```

### 9.2 写入安全

```
命令消费线程写入:
  ├─ 审计日志文件: 单线程写入, 无竞争
  ├─ Redis RPUSH reply: redis-py 线程安全
  └─ 调用各 Engine 方法:
      ├─ TradingNode.stop() → 在新线程中执行 (self._cmd_shutdown)
      ├─ SignalEngine.pause() → 设置布尔标志 (原子)
      └─ ExecutionEngine.close_position() → ThreadPool 提交
```

---

## 10. 改动文件清单与步骤

### 步骤 1: 修改 CommandHandler（核心改动）

| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/infra/command_handler.py` | **修改** | exchange→node_id; CacheKey 统一; 审计日志; PONG 增强; 新常量 |

**具体改动**:
1. `__init__` 参数 `exchange` → `node_id`
2. `self._key` 和 `self._reply_key` 改用 `CacheKey.cmd()` / `CacheKey.cmd_reply()`
3. 新增 `_audit_log()` 方法
4. `_dispatch()` 中调用 `_audit_log()`
5. `_send_pong()` 增加 `node_id`, `state`, `ts` 字段
6. 新增常量 `CMD_CLOSE_POSITION`, `CMD_STOP_STRATEGY`
7. 删除 `_CMD_KEY_TEMPLATE`, `_REPLY_KEY_TEMPLATE` (改用 CacheKey)
8. import 新增: `from ztrade.infra.cache import CacheKey`

### 步骤 2: 修改 TradingNode

| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/trading_node/node.py` | **修改** | CommandHandler 构造参数; _register_commands 新增 2 命令; 新增 2 handler 方法 |

**具体改动**:
1. CommandHandler 构造: `exchange=` → `node_id=self._node_id`
2. `_register_commands()` 新增 CLOSE_POSITION, STOP_STRATEGY 注册
3. 新增 `_cmd_close_position(self, cmd)` 方法
4. 新增 `_cmd_stop_strategy(self, cmd)` 方法
5. import 新增: `CMD_CLOSE_POSITION, CMD_STOP_STRATEGY`

### 步骤 3: 新增单元测试

| 文件 | 操作 | 说明 |
|------|------|------|
| `tests/unit/test_command_handler_m08.py` | **新建** | node_id 迁移 + 审计 + CLOSE_POSITION + STOP_STRATEGY |

---

## 11. 单元测试框架

```python
# tests/unit/test_command_handler_m08.py

"""CommandHandler M08 增强测试。"""

import json
import pytest
from pathlib import Path
from unittest.mock import MagicMock
from ztrade.infra.command_handler import (
    CommandHandler, CMD_SHUTDOWN, CMD_PING,
    CMD_CLOSE_POSITION, CMD_STOP_STRATEGY,
)


@pytest.fixture
def handler(tmp_path):
    """创建使用临时审计目录的 CommandHandler。"""
    h = CommandHandler(node_id="binance_live", redis_client=None)
    h._audit_path = tmp_path / "commands_binance_live.jsonl"
    return h


class TestNodeIdMigration:
    """测试 exchange → node_id 迁移。"""

    def test_redis_key_uses_node_id(self):
        h = CommandHandler(node_id="binance_live", redis_client=None)
        assert h._key == "cmd:binance_live"
        assert h._reply_key == "cmd:binance_live:reply"

    def test_pong_contains_node_id(self):
        redis = MagicMock()
        h = CommandHandler(node_id="binance_live", redis_client=redis)
        h._send_pong("req-001")
        redis.rpush.assert_called_once()
        reply_json = redis.rpush.call_args[0][1]
        reply = json.loads(reply_json)
        assert reply["node_id"] == "binance_live"
        assert reply["type"] == "PONG"
        assert "ts" in reply


class TestCommandDispatch:
    """测试命令分发。"""

    def test_registered_handler_called(self, handler):
        callback = MagicMock()
        handler.register(CMD_SHUTDOWN, callback)
        handler.inject({"type": "SHUTDOWN"})
        handler.poll()
        callback.assert_called_once()

    def test_unknown_command_logs_warning(self, handler):
        handler.inject({"type": "UNKNOWN_CMD"})
        result = handler.poll()
        assert result is not None  # 命令被消费但无 handler

    def test_handler_exception_does_not_break(self, handler):
        bad_handler = MagicMock(side_effect=RuntimeError("boom"))
        good_handler = MagicMock()
        handler.register(CMD_SHUTDOWN, bad_handler)
        handler.register(CMD_SHUTDOWN, good_handler)
        handler.inject({"type": "SHUTDOWN"})
        handler.poll()
        bad_handler.assert_called_once()
        good_handler.assert_called_once()  # 不受 bad_handler 影响


class TestAuditLog:
    """测试审计日志。"""

    def test_audit_log_written(self, handler, tmp_path):
        callback = MagicMock()
        handler.register(CMD_SHUTDOWN, callback)
        handler.inject({
            "type": "SHUTDOWN",
            "actor": "user",
            "reason": "maintenance",
        })
        handler.poll()

        audit_file = tmp_path / "commands_binance_live.jsonl"
        assert audit_file.exists()
        lines = audit_file.read_text().strip().split("\n")
        assert len(lines) == 1
        record = json.loads(lines[0])
        assert record["data"]["command_type"] == "SHUTDOWN"
        assert record["data"]["actor"] == "user"
        assert record["data"]["result"] == "success"

    def test_audit_log_records_error(self, handler, tmp_path):
        bad = MagicMock(side_effect=RuntimeError("fail"))
        handler.register("TEST", bad)
        handler.inject({"type": "TEST"})
        handler.poll()

        audit_file = tmp_path / "commands_binance_live.jsonl"
        lines = audit_file.read_text().strip().split("\n")
        record = json.loads(lines[0])
        assert record["data"]["result"] == "error"


class TestClosePosition:
    """测试 CLOSE_POSITION 命令。"""

    def test_close_position_dispatched(self, handler):
        callback = MagicMock()
        handler.register(CMD_CLOSE_POSITION, callback)
        handler.inject({
            "type": "CLOSE_POSITION",
            "payload": {"instrument_id": "BTCUSDT"},
            "actor": "user",
            "reason": "manual close",
        })
        handler.poll()
        callback.assert_called_once()
        cmd = callback.call_args[0][0]
        assert cmd["payload"]["instrument_id"] == "BTCUSDT"


class TestStopStrategy:
    """测试 STOP_STRATEGY 命令。"""

    def test_stop_strategy_dispatched(self, handler):
        callback = MagicMock()
        handler.register(CMD_STOP_STRATEGY, callback)
        handler.inject({
            "type": "STOP_STRATEGY",
            "payload": {"strategy_id": "macro_btc"},
        })
        handler.poll()
        callback.assert_called_once()


class TestInjection:
    """测试无 Redis 模式。"""

    def test_inject_and_poll(self, handler):
        callback = MagicMock()
        handler.register("TEST", callback)
        handler.inject({"type": "TEST", "data": "hello"})
        result = handler.poll()
        assert result == {"type": "TEST", "data": "hello"}
        callback.assert_called_once()

    def test_poll_empty(self, handler):
        result = handler.poll()
        assert result is None
```

---

## 12. 验证清单

- [ ] `CommandHandler(node_id="binance_live")._key` == `"cmd:binance_live"`
- [ ] `CommandHandler(node_id="binance_live")._reply_key` == `"cmd:binance_live:reply"`
- [ ] PING → PONG 回复包含 `node_id`, `state`, `ts` 字段
- [ ] SHUTDOWN 命令 → handler 回调被调用
- [ ] CLOSE_POSITION 命令 → handler 收到完整 payload
- [ ] STOP_STRATEGY 命令 → handler 收到完整 payload
- [ ] Handler 异常 → 不影响同一命令的其他 handler
- [ ] 审计日志文件 `data/audit_logs/commands_{node_id}.jsonl` 被创建
- [ ] 审计日志包含 command_type, actor, reason, result 字段
- [ ] Handler 异常 → 审计日志 result="error"
- [ ] inject() + poll() → 命令正常分发（无 Redis 模式）
- [ ] Redis BLPOP 超时 → poll_blocking 返回 None, 不报错
- [ ] TradingNode 中 CommandHandler 使用 node_id 初始化
- [ ] TradingNode._register_commands() 注册 7 种命令

---

## 13. 与后续模块的接口约定

| 后续模块 | 从 M08 获取 | 使用方式 |
|---------|------------|---------|
| M05 ExecutionEngine | CLOSE_POSITION 命令分发 | TradingNode 转发到 ExecutionEngine.close_position() |
| M03 SignalEngine | PAUSE/RESUME/STOP_STRATEGY 命令分发 | TradingNode 转发到 SignalEngine.pause()/resume()/stop_strategy() |
| M09 WebAPI | Redis cmd:{node_id} 队列 + reply 队列 | POST /command → RPUSH; GET /ping → BLPOP reply |
| M07 DecisionStore | 审计日志文件 | 可选: 将审计记录同步到 operation_audit 表 (v2) |
