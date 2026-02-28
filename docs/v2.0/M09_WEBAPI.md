# 模块 ⑨ WebAPI 层 — 可执行技术方案

**模块编号**: M09
**依赖**: M01(基础设施), M02(DataEngine), M04(RiskEngine), M05(ExecutionEngine), M06(ProtectionEngine), M07(DecisionStore), M08(CommandHandler)
**被依赖**: M10(前端)
**预估工时**: 12-16h
**涉及文件**: 11 个修改 + 7 个新建

---

## 1. 模块在系统中的位置

```
┌─────────────────────────────────────────────────────────────┐
│                     Vue3 前端 (M10)                          │
│  ┌──────────┐  ┌──────────┐  ┌──────────┐  ┌────────────┐  │
│  │NodeStore │  │ WSStore  │  │ApiClient│  │ Composables│  │
│  └─────┬────┘  └─────┬────┘  └─────┬────┘  └──────┬─────┘  │
│        │             │             │               │        │
└────────┼─────────────┼─────────────┼───────────────┼────────┘
         │             │             │               │
   ══════╪═════════════╪═════════════╪═══════════════╪════════
   ║  ┌──┴─────────────┴─────────────┴───────────────┴──────┐ ║
   ║  │              M09 WebAPI 层                           │ ║
   ║  │  ┌─────────┐ ┌──────────┐ ┌───────────┐ ┌────────┐ │ ║
   ║  │  │ FastAPI │ │WebSocket │ │ Response  │ │ Audit  │ │ ║
   ║  │  │ Routes  │ │ Bridge   │ │ Wrapper   │ │ Logger │ │ ║
   ║  │  │(48 APIs)│ │(snapshot │ │({code,msg │ │(JSONL) │ │ ║
   ║  │  │         │ │ +alert)  │ │ ,data})   │ │        │ │ ║
   ║  │  └────┬────┘ └───┬─────┘ └─────┬─────┘ └───┬────┘ │ ║
   ║  │       │          │             │            │      │ ║
   ║  │  ┌────┴──────────┴─────────────┴────────────┴────┐ │ ║
   ║  │  │              deps.py (依赖注入)                │ │ ║
   ║  │  │  NodeRegistry | Redis | DecisionStore(RO)     │ │ ║
   ║  │  └───────────────────────────────────────────────┘ │ ║
   ║  └────────────────────────────────────────────────────┘ ║
   ═══════════════════════════════════════════════════════════
         │          │           │            │
   ┌─────┴──┐ ┌────┴───┐ ┌────┴────┐ ┌─────┴──────┐
   │ Redis  │ │Trading │ │Decision │ │ Audit Logs │
   │ Cache  │ │ Nodes  │ │ Store   │ │ (JSONL)    │
   └────────┘ └────────┘ └─────────┘ └────────────┘
```

**职责边界**:
- 提供 48 个 REST API 端点（7 个业务模块 + 1 个横切审计）
- 提供 WebSocket 实时快照（2s 间隔）+ 告警事件推送
- 统一响应格式 `{code, message, data}`
- 审计日志写入（JSONL 格式，ELK 友好）
- API Key 认证 + Webhook HMAC 签名验证

**不负责**:
- 业务逻辑执行（由各 Engine 模块负责）
- Redis 数据写入（由 TradingNode 写入，WebAPI 只读）
- 前端渲染（由 M10 Vue3 负责）

---

## 2. 业务流程

### 2.1 HTTP 请求处理流程

```
客户端请求
  │
  ▼
FastAPI 中间件
  ├─ CORS 处理
  ├─ API Key 验证 (verify_api_key)
  ├─ 审计日志中间件 (写操作自动记录)
  │
  ▼
路由层 (routes/*.py)
  ├─ 参数解析: exchange(path) + mode(query, default="live")
  ├─ node_id 解析: make_node_id(exchange, mode) → "binance_live"
  ├─ 节点查找: deps.get_node_or_404(exchange, mode)
  │
  ├─ 读操作
  │   ├─ Redis 读取: Cache / SCAN / HGETALL
  │   ├─ SQLite 读取: DecisionStore (readonly)
  │   └─ 内存读取: TradingNode 属性
  │
  ├─ 写操作 (需审计日志)
  │   ├─ 命令发送: cmd:{node_id} LIST RPUSH
  │   ├─ 配置修改: config:{node_id}:risk HMSET
  │   └─ 告警确认: alert_history UPDATE
  │
  ▼
响应包装 (ApiResponse)
  └─ {"code": 0, "message": "success", "data": {...}}
```

### 2.2 WebSocket 生命周期

```
客户端连接 ws://host/ws
  │
  ▼
WSManager.connect(ws)
  │
  ├─ 立即发送初始 snapshot
  │
  ├─ 启动 2s 定时循环
  │   ├─ 构建 snapshot (读取所有节点 Redis 数据)
  │   ├─ 发送给所有已连接客户端
  │   └─ 处理客户端 ping → 回复 pong
  │
  ├─ Redis Pub/Sub 监听 (新增: alert bridge)
  │   ├─ 订阅 pub:{node_id}:alert (所有已知节点)
  │   ├─ 收到 alert → 立即推送 event 消息
  │   └─ 同时写入 alert_history 表
  │
  └─ 断线处理
      ├─ WSManager.disconnect(ws)
      └─ 客户端降级: 冻结快照 → HTTP 轮询
```

### 2.3 审计日志流程

```
写操作触发
  │
  ├─ 配置修改 (PUT /config)
  │   └─ 记录: {actor, event_type:"config_change", change:{key, old, new}, reason}
  │
  ├─ 命令发送 (POST /command)
  │   └─ 记录: {actor, event_type:"command", command_type, node_id, reason}
  │
  ├─ 告警确认 (POST /alerts/{id}/ack)
  │   └─ 记录: {actor, event_type:"alert_ack", alert_id}
  │
  ├─ AI 操作 (POST /ai/{exchange}/action/{id}/approve)
  │   └─ 记录: {actor, event_type:"ai_action", action_id, approved}
  │
  ├─ 手动平仓 (POST /positions/{exchange}/{symbol}/close)
  │   └─ 记录: {actor, event_type:"manual_close", symbol, reason}
  │
  ├─ 风险恢复 (POST /risk/{exchange}/resume)
  │   └─ 记录: {actor, event_type:"risk_override", action:"resume", reason}
  │
  └─ 写入 data/audit_logs/{YYYY-MM-DD}.jsonl (追加写入)
```

---

## 3. 统一响应格式

### 3.1 ApiResponse 包装器

> 当前代码直接返回 Pydantic model，需要改造为统一格式。

```python
"""ztrade/webapi/response.py — 统一响应包装（新建）"""

from __future__ import annotations

from typing import Any, Generic, Optional, TypeVar
from pydantic import BaseModel

T = TypeVar("T")


class ApiResponse(BaseModel, Generic[T]):
    """统一 API 响应格式。

    成功: {"code": 0, "message": "success", "data": ...}
    错误: {"code": 400, "message": "错误描述", "data": null}
    """
    code: int = 0
    message: str = "success"
    data: Optional[T] = None


class PaginatedData(BaseModel, Generic[T]):
    """分页数据包装。"""
    total: int
    items: list[T]
    limit: int
    offset: int


def ok(data: Any = None, message: str = "success") -> dict:
    """快捷成功响应。"""
    return {"code": 0, "message": message, "data": data}


def ok_list(items: list, total: int, limit: int, offset: int) -> dict:
    """快捷分页响应。"""
    return {
        "code": 0,
        "message": "success",
        "data": {
            "total": total,
            "items": items,
            "limit": limit,
            "offset": offset,
        },
    }


def err(code: int, message: str) -> dict:
    """快捷错误响应。"""
    return {"code": code, "message": message, "data": None}
```

### 3.2 错误处理中间件

```python
"""添加到 app.py — 全局异常处理器"""

from fastapi import Request
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError

@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"code": exc.status_code, "message": exc.detail, "data": None},
    )

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={"code": 422, "message": str(exc), "data": None},
    )
```

---

## 4. API 端点完整规范

### 4.1 端点一览（48 个）

| # | 方法 | 路径 | 模块 | 状态 | 数据源 |
|---|------|------|------|------|--------|
| **运维监控 (5+3)** | | | | | |
| 1 | GET | /nodes | 运维 | ✅已有 | Registry+Redis |
| 2 | GET | /nodes/{exchange}?mode= | 运维 | ⚠️改造 | Registry+Redis |
| 3 | POST | /nodes/{exchange}/command?mode= | 运维 | ⚠️改造 | cmd:{node_id} |
| 4 | GET | /nodes/{exchange}/freshness?mode= | 运维 | 🆕新增 | candle:{node_id}:* |
| 5 | GET | /alerts?node_id=&type=&severity=&status= | 运维 | 🆕新增 | alert_history |
| 6 | POST | /alerts/{alert_id}/ack | 运维 | 🆕新增 | alert_history |
| 7 | POST | /alerts/{alert_id}/dismiss | 运维 | 🆕新增 | alert_history |
| 8 | GET | /system/resources | 运维 | 🆕新增 | psutil |
| **决策实验室 (7+2)** | | | | | |
| 9 | GET | /decisions/traces?node_id= | 决策 | ⚠️改造 | DecisionStore |
| 10 | GET | /decisions/traces/{id} | 决策 | ✅已有 | DecisionStore |
| 11 | GET | /decisions/traces/{id}/full | 决策 | ✅已有 | DecisionStore |
| 12 | GET | /decisions/risk-checks/{id} | 决策 | ✅已有 | DecisionStore |
| 13 | GET | /decisions/interceptions?node_id= | 决策 | ⚠️改造 | DecisionStore |
| 14 | GET | /decisions/risk/stats?node_id= | 决策 | ⚠️改造 | DecisionStore |
| 15 | GET | /decisions/stats/timeline?node_id=&granularity= | 决策 | 🆕新增 | DecisionStore |
| 16 | GET | /decisions/stats/by-strategy?node_id= | 决策 | 🆕新增 | DecisionStore |
| **仓位管理 (4+3)** | | | | | |
| 17 | GET | /positions | 仓位 | ✅已有 | Registry |
| 18 | GET | /positions/{exchange}?mode= | 仓位 | ⚠️改造 | Registry+Redis |
| 19 | GET | /positions/{exchange}/detail/{symbol}?strategy_id=&mode= | 仓位 | 🆕新增 | Redis+DecisionStore |
| 20 | POST | /positions/{exchange}/{symbol}/close?mode= | 仓位 | 🆕新增 | cmd:{node_id} |
| 21 | GET | /positions/{exchange}/history?mode=&symbol= | 仓位 | 🆕新增 | DecisionStore |
| **风险大脑 (1+3)** | | | | | |
| 22 | GET | /risk/{exchange}?mode= | 风控 | ⚠️改造 | Registry+Redis |
| 23 | GET | /risk/{exchange}/history?mode=&rule_id=&start_ms=&end_ms= | 风控 | 🆕新增 | DecisionStore |
| 24 | POST | /risk/{exchange}/emergency?mode= | 风控 | 🆕新增 | cmd:{node_id} |
| 25 | POST | /risk/{exchange}/resume?mode= | 风控 | 🆕新增 | cmd:{node_id}+AI Tier3 |
| **配置 (4)** | | | | | |
| 26 | GET | /config/{exchange}?mode= | 配置 | ⚠️改造 | config:{node_id}:risk |
| 27 | PUT | /config/{exchange}?mode= | 配置 | ⚠️改造 | config:{node_id}:risk |
| 28 | PUT | /config/{exchange}/{key}?mode= | 配置 | ⚠️改造 | config:{node_id}:risk |
| 29 | DELETE | /config/{exchange}/reset?mode= | 配置 | ⚠️改造 | config:{node_id}:risk |
| **策略实验室 (4)** | | | | | |
| 30 | GET | /strategy/{exchange}?mode= | 策略 | 🆕新增 | SignalEngine 内存 |
| 31 | GET | /strategy/{exchange}/{strategy_id} | 策略 | 🆕新增 | SignalEngine 内存 |
| 32 | GET | /strategy/{exchange}/{strategy_id}/signals | 策略 | 🆕新增 | DecisionStore |
| 33 | GET | /strategy/{exchange}/{strategy_id}/audit | 策略 | 🆕新增 | audit_logs |
| **实时行情 (3)** | | | | | |
| 34 | GET | /market/{exchange}/candles?mode=&symbol=&interval= | 行情 | 🆕新增 | Redis candle |
| 35 | GET | /market/{exchange}/symbols?mode= | 行情 | 🆕新增 | DataEngine 内存 |
| 36 | GET | /market/{exchange}/status?mode= | 行情 | 🆕新增 | ConnectionManager |
| **AI (7+3)** | | | | | |
| 37 | GET | /ai/{exchange}/status?mode= | AI | ⚠️改造 | AIAutonomy 内存 |
| 38 | GET | /ai/{exchange}/audit | AI | ✅已有 | AIAuditLog |
| 39 | POST | /ai/{exchange}/action/{id}/approve | AI | ⚠️改造 | AIActuator |
| 40 | POST | /ai/{exchange}/action/{id}/reject | AI | ⚠️改造 | AIActuator |
| 41 | GET | /ai/{exchange}/pending?mode= | AI | 🆕新增 | AIAutonomy 内存 |
| 42 | POST | /ai/{exchange}/chat?mode= | AI | 🆕新增 | AI Chat (内存) |
| 43 | GET | /ai/{exchange}/chat/history?mode=&limit= | AI | 🆕新增 | chat_history |
| 44 | GET | /ai/{exchange}/patrol/latest?mode= | AI | 🆕新增 | AIAutonomy 内存 |
| **横切 (3)** | | | | | |
| 45 | GET | /trades?node_id= | 交易 | ⚠️改造 | DecisionStore |
| 46 | POST | /webhook | Webhook | ⚠️改造 | cmd:{node_id} |
| 47 | GET | /audit?node_id=&actor_type=&event_type=&start_ms=&end_ms= | 审计 | 🆕新增 | audit_logs |
| 48 | GET | /backtest | 回测 | ⚠️改造 | BacktestEngine |

### 4.2 通用参数约定

```python
"""所有 /{exchange} 端点的通用参数"""

# Path 参数
exchange: str                    # "binance" | "okx"

# Query 参数
mode: str = "live"               # "live" | "paper"（默认 "live"）
limit: int = 100                 # 分页大小（默认 100，最大 1000）
offset: int = 0                  # 分页偏移（默认 0）

# node_id 计算
# deps.get_node_or_404(exchange, mode) 内部调用:
#   node_id = make_node_id(exchange, mode)  →  "binance_live"
```

---

## 5. 各端点详细规范

### 5.1 运维监控模块

#### GET /api/v1/nodes (已有，无需改动)

```python
# Response
{
    "code": 0,
    "message": "success",
    "data": [
        {
            "node_id": "binance_live",
            "exchange": "binance",
            "mode": "live",
            "state": "RUNNING",
            "connections": {"market_ws": "connected", "private_ws": "connected", "redis": "connected"},
            "heartbeat_ago_s": 2.3,
            "symbols": ["BTCUSDT", "ETHUSDT"],
            "uptime_s": 86400.5,
            "risk_state": "NORMAL",
            "active_positions": 3,
            "pending_alerts": 0
        }
    ]
}
```

#### GET /api/v1/nodes/{exchange}?mode= (改造)

改造点:
- 增加 `mode` 查询参数
- 增加 `node_id`, `heartbeat_ago_s`, `symbols`, `uptime_s`, `risk_state`, `active_positions`, `pending_alerts` 字段

```python
@router.get("/{exchange}", response_model=dict)
def get_node(exchange: str, mode: str = Query("live")):
    node = deps.get_node_or_404(exchange, mode)
    # ... 构建扩展 NodeStatus ...
    return ok(data=node_status)
```

#### POST /api/v1/nodes/{exchange}/command?mode= (改造)

改造点:
- 增加 `mode` 查询参数
- 增加 `CLOSE_POSITION`, `STOP_STRATEGY` 命令类型
- 增加 `reason` 字段 (必填)
- 增加审计日志记录

```python
class CommandRequest(BaseModel):
    type: str                    # CommandType 枚举值
    payload: dict = {}           # 命令参数 (如 symbol, strategy_id)
    reason: str                  # 必填: 操作原因
    request_id: str | None = None

# 新增命令示例:
# CLOSE_POSITION: {"type": "CLOSE_POSITION", "payload": {"symbol": "BTCUSDT", "strategy_id": "macro_btc"}, "reason": "Manual close"}
# STOP_STRATEGY:  {"type": "STOP_STRATEGY",  "payload": {"strategy_id": "macro_btc"}, "reason": "Performance degraded"}
```

#### GET /api/v1/nodes/{exchange}/freshness?mode= (新增)

```python
@router.get("/{exchange}/freshness")
def get_data_freshness(exchange: str, mode: str = Query("live")):
    """获取各品种 K 线数据新鲜度。"""
    node = deps.get_node_or_404(exchange, mode)
    node_id = make_node_id(exchange, mode)

    # SCAN state:{node_id}:candle:* 获取所有 K 线 key
    # 对每个 key 读取 ts_close 字段，计算 now - ts_close = stale_seconds

    return ok(data={
        "node_id": node_id,
        "symbols": [
            {
                "symbol": "BTCUSDT",
                "interval": "1m",
                "last_close_ms": 1740481920000,
                "stale_seconds": 5.2,
                "status": "fresh"       # fresh(<30s) | stale(30-60s) | critical(>60s)
            }
        ]
    })
```

#### GET /api/v1/alerts?node_id=&type=&severity=&status=&limit=&offset= (新增)

```python
@router.get("")
def list_alerts(
    node_id: str | None = Query(None),
    type: str | None = Query(None),         # AlertType 枚举值
    severity: str | None = Query(None),     # AlertSeverity 枚举值
    status: str | None = Query(None, description="active|acknowledged|dismissed"),
    since_ms: int | None = Query(None, description="只返回此时间戳之后的告警"),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    """查询告警历史。支持按 node_id、类型、严重度、状态过滤。"""
    # 从 alert_history 表查询
    # 注意: context 和 suggested_action 不在表中，前端根据 type 自行生成

    return ok_list(items=alerts, total=total, limit=limit, offset=offset)
```

```python
# 响应示例
{
    "code": 0,
    "message": "success",
    "data": {
        "total": 42,
        "items": [
            {
                "alert_id": "alert_def456",
                "timestamp_ms": 1740481925000,
                "node_id": "binance_live",
                "type": "risk_trigger",
                "severity": "critical",
                "message": "Daily loss circuit breaker triggered (R1)",
                "status": "active"
            }
        ],
        "limit": 100,
        "offset": 0
    }
}
```

#### POST /api/v1/alerts/{alert_id}/ack (新增)

```python
@router.post("/{alert_id}/ack")
def ack_alert(alert_id: str):
    """确认告警（标记为 acknowledged）。"""
    # UPDATE alert_history SET status='acknowledged' WHERE alert_id=? AND status='active'
    # + 审计日志
    return ok(data={"alert_id": alert_id, "status": "acknowledged"})
```

#### POST /api/v1/alerts/{alert_id}/dismiss (新增)

```python
@router.post("/{alert_id}/dismiss")
def dismiss_alert(alert_id: str):
    """消除告警（标记为 dismissed）。"""
    # UPDATE alert_history SET status='dismissed' WHERE alert_id=?
    # + 审计日志
    return ok(data={"alert_id": alert_id, "status": "dismissed"})
```

#### GET /api/v1/system/resources (新增)

```python
@router.get("/resources")
def system_resources():
    """获取系统资源使用情况。"""
    import psutil
    return ok(data={
        "cpu_percent": psutil.cpu_percent(interval=0.1),
        "memory_percent": psutil.virtual_memory().percent,
        "memory_used_mb": psutil.virtual_memory().used // (1024 * 1024),
        "disk_percent": psutil.disk_usage("/").percent,
        "ws_connections": manager.count,
        "registered_nodes": len(deps._node_registry),
    })
```

### 5.2 决策实验室模块

#### GET /api/v1/decisions/traces?node_id= (改造)

改造点:
- 增加 `node_id` 过滤参数
- 三表 JOIN 查询（signal_traces + risk_check_traces + order_intents）
- 返回统一 `{code, message, data}` 格式

```python
@router.get("/traces")
def list_signal_traces(
    node_id: str | None = Query(None),
    start_ms: int | None = Query(None),
    end_ms: int | None = Query(None),
    symbol: str | None = Query(None),
    strategy: str | None = Query(None),
    source: str | None = Query(None),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    # 查询逻辑同已有，增加 node_id 过滤:
    # WHERE ... AND (node_id = ? OR ? IS NULL)
    return ok_list(items=traces, total=total, limit=limit, offset=offset)
```

#### GET /api/v1/decisions/stats/timeline?node_id=&granularity= (新增)

```python
@router.get("/stats/timeline")
def decision_timeline(
    node_id: str | None = Query(None),
    granularity: str = Query("1h", description="1h|4h|1d"),
    start_ms: int | None = Query(None),
    end_ms: int | None = Query(None),
):
    """决策时间线统计。按时间粒度聚合 APPROVED/DENIED/REDUCED 数量。"""
    # SQL: GROUP BY (timestamp_ms / granularity_ms)
    return ok(data={
        "granularity": granularity,
        "buckets": [
            {
                "timestamp_ms": 1740481920000,
                "approved": 12,
                "denied": 3,
                "reduced": 2,
                "total": 17,
            }
        ]
    })
```

#### GET /api/v1/decisions/stats/by-strategy?node_id= (新增)

```python
@router.get("/stats/by-strategy")
def decision_by_strategy(
    node_id: str | None = Query(None),
    start_ms: int | None = Query(None),
    end_ms: int | None = Query(None),
):
    """按策略聚合决策统计。"""
    # SQL: GROUP BY strategy_name
    return ok(data={
        "strategies": [
            {
                "strategy_name": "MACrossStrategy",
                "total_signals": 150,
                "approved": 120,
                "denied": 20,
                "reduced": 10,
                "approval_rate": 80.0,
                "avg_reduction_pct": 15.5,
            }
        ]
    })
```

### 5.3 仓位管理模块

#### GET /api/v1/positions/{exchange}?mode= (改造)

改造点:
- 增加 `mode` 查询参数
- 增加 `bracket` 嵌套字段（TP/SL 状态）
- 增加 `signal_id` 字段
- 增加 `position_id` 字段
- 增加 `current_price`, `unrealized_pnl_pct` 字段

```python
# 改造后的 PositionOut
class PositionOut(BaseModel):
    position_id: str
    instrument_id: str
    strategy_id: str
    signal_id: str | None = None
    side: str
    quantity: str                # Decimal 字符串
    avg_entry_price: str
    current_price: str | None = None
    unrealized_pnl: str
    unrealized_pnl_pct: str | None = None
    bracket: BracketInfo | None = None


class BracketInfo(BaseModel):
    tp_price: str | None = None
    tp_order_id: str | None = None
    tp_status: str | None = None   # BracketStatus 枚举值
    sl_price: str | None = None
    sl_order_id: str | None = None
    sl_status: str | None = None
    distance_to_tp_pct: str | None = None
    distance_to_sl_pct: str | None = None
    risk_level: str | None = None  # low | medium | high | critical
```

#### GET /api/v1/positions/{exchange}/detail/{symbol}?strategy_id=&mode= (新增)

```python
@router.get("/{exchange}/detail/{symbol}")
def position_detail(
    exchange: str,
    symbol: str,
    strategy_id: str | None = Query(None),
    mode: str = Query("live"),
):
    """获取单个持仓的完整详情，包含决策链路。"""
    # 1. 从 Redis 读取持仓数据 (state:{node_id}:position:{strategy_id}:{symbol})
    # 2. 从 Redis 读取 bracket 数据 (state:{node_id}:bracket:{position_id})
    # 3. 从 DecisionStore 读取关联的 signal_trace + risk_check + order_intent
    return ok(data={
        "position": position_out,
        "decision_trace": {
            "signal": signal_summary,
            "risk_check": risk_summary,
            "order_intent": intent_summary,
        }
    })
```

#### POST /api/v1/positions/{exchange}/{symbol}/close?mode= (新增)

```python
class ClosePositionRequest(BaseModel):
    strategy_id: str | None = None    # 为空则关闭该品种所有持仓
    reason: str                       # 必填: 平仓原因

@router.post("/{exchange}/{symbol}/close")
def close_position(exchange: str, symbol: str, mode: str = Query("live"), req: ClosePositionRequest):
    """手动平仓。通过 cmd:{node_id} 队列发送 CLOSE_POSITION 命令。"""
    node_id = make_node_id(exchange, mode)
    payload = {
        "type": "CLOSE_POSITION",
        "payload": {"symbol": symbol, "strategy_id": req.strategy_id},
        "reason": req.reason,
        "actor": "user",     # 从 API Key / Session 推断
    }
    # RPUSH cmd:{node_id}
    # + 审计日志
    return ok(data={"accepted": True, "message": "Close command queued"})
```

#### GET /api/v1/positions/{exchange}/history?mode=&symbol= (新增)

```python
@router.get("/{exchange}/history")
def position_history(
    exchange: str,
    mode: str = Query("live"),
    symbol: str | None = Query(None),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    """获取已关闭持仓历史。"""
    # 从 DecisionStore order_intents 查询 status=CLOSED 的记录
    # JOIN signal_traces 获取策略名称和方向
    return ok_list(items=history, total=total, limit=limit, offset=offset)
```

### 5.4 风险大脑模块

#### GET /api/v1/risk/{exchange}?mode= (改造)

改造点:
- 增加 `mode` 查询参数
- R1-R8 全部返回 `usage_pct`（当前值/阈值 * 100）
- 增加 `engine_state` (READY/HALTED)
- 增加 `halted_reason`, `halted_since_ms`
- R8 返回 `usage_pct: null` 和 `status: "N/A"`

```python
# 改造后的 RiskStatus
class RiskStatus(BaseModel):
    engine_state: str                # EngineState 枚举值
    halted_reason: str | None = None
    halted_since_ms: int | None = None
    auto_recovery_threshold_pct: float  # R1 阈值 * 70%
    rules: list[RuleStatus]
    daily_pnl_pct: float
    margin_usage_pct: float


class RuleStatus(BaseModel):
    rule_id: str                     # "R1" - "R8"
    name: str
    phase: int                       # 1-4
    status: str                      # PASS | WARN | FAIL | N/A
    usage_pct: float | None = None   # current / threshold * 100, null for R8
    current_value: str | None = None
    threshold: str | None = None
    description: str | None = None
```

#### GET /api/v1/risk/{exchange}/history?mode=&rule_id= (新增)

```python
@router.get("/{exchange}/history")
def risk_history(
    exchange: str,
    mode: str = Query("live"),
    rule_id: str | None = Query(None),
    start_ms: int | None = Query(None),
    end_ms: int | None = Query(None),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    """风控触发历史。从 risk_check_traces 查询被触发的规则。"""
    node_id = make_node_id(exchange, mode)
    # SQL: SELECT FROM risk_check_traces WHERE node_id=? AND triggered_rules LIKE '%R1%'
    return ok_list(items=history, total=total, limit=limit, offset=offset)
```

#### POST /api/v1/risk/{exchange}/emergency?mode= (新增)

```python
class EmergencyRequest(BaseModel):
    reason: str                      # 必填

@router.post("/{exchange}/emergency")
def emergency_stop(exchange: str, mode: str = Query("live"), req: EmergencyRequest):
    """紧急停止。发送 PAUSE 命令，触发所有持仓平仓。"""
    node_id = make_node_id(exchange, mode)
    # 1. 发送 PAUSE 命令
    # 2. 如果有持仓，发送 CLOSE_ALL 命令
    # 3. 审计日志
    return ok(data={"accepted": True, "message": "Emergency stop initiated"})
```

#### POST /api/v1/risk/{exchange}/resume?mode= (新增)

> 注意: 此端点需要 AI Tier 3 确认流程（双重确认）

```python
class ResumeRequest(BaseModel):
    reason: str                      # 必填
    confirm: str                     # 必须输入 "CONFIRM"

@router.post("/{exchange}/resume")
def resume_from_halt(exchange: str, mode: str = Query("live"), req: ResumeRequest):
    """从 HALTED 状态恢复。需要双重确认。

    流程:
    1. 验证 confirm == "CONFIRM"
    2. 生成 pending_action (AI Tier 3)
    3. 前端展示二次确认弹窗
    4. 用户确认 → POST /ai/{exchange}/action/{id}/approve → 执行恢复

    注意: 系统已有自动恢复机制（日亏损 < R1阈值*70% 时自动恢复），
    此端点用于在自动恢复条件未满足时手动强制恢复。
    """
    if req.confirm != "CONFIRM":
        raise HTTPException(status_code=400, detail="Must confirm with 'CONFIRM' string")

    # 发送 RESUME 命令
    # + 审计日志 (event_type="risk_override")
    return ok(data={"accepted": True, "message": "Resume command sent"})
```

### 5.5 配置模块 (改造)

所有 4 个端点的改造点:
- 增加 `mode` 查询参数
- 使用 `deps.get_node_or_404(exchange, mode)` 替代 `deps._node_registry.get(exchange)`
- PUT 操作增加 `reason` 必填字段
- 所有写操作增加审计日志
- 响应包装为 `{code, message, data}`

```python
class ConfigUpdateRequest(BaseModel):
    params: dict[str, float]
    reason: str                      # 必填: 修改原因

@router.put("/{exchange}")
def update_config(exchange: str, mode: str = Query("live"), req: ConfigUpdateRequest):
    node = deps.get_node_or_404(exchange, mode)
    rt = getattr(node, "_runtime_config", None)
    if rt is None:
        raise HTTPException(status_code=503, detail="RuntimeConfig not available")

    old_values = {k: rt.get(k) for k in req.params}
    rt.update(req.params)

    # 审计日志
    audit_logger.log(
        actor="user",
        actor_type=ActorType.USER,
        event_type=AuditEventType.CONFIG_CHANGE,
        node_id=make_node_id(exchange, mode),
        change={"params": req.params, "old_values": old_values},
        reason=req.reason,
    )

    return ok(data={"exchange": exchange, "mode": mode, "params": rt.get_all()})
```

### 5.6 策略实验室模块 (全新)

#### GET /api/v1/strategy/{exchange}?mode= (新增)

```python
@router.get("/{exchange}")
def list_strategies(exchange: str, mode: str = Query("live")):
    """获取策略列表。从 SignalEngine 内存读取（v1 只读）。"""
    node = deps.get_node_or_404(exchange, mode)
    signal_engine = getattr(node, "_signal_engine", None)
    if signal_engine is None:
        return ok(data=[])

    strategies = []
    for strategy in signal_engine.strategies:
        strategies.append({
            "strategy_id": strategy.strategy_id,
            "class_name": strategy.__class__.__name__,
            "instruments": strategy.instruments,
            "params": strategy.get_params() if hasattr(strategy, "get_params") else {},
            "enabled": getattr(strategy, "_enabled", True),
        })
    return ok(data=strategies)
```

#### GET /api/v1/strategy/{exchange}/{strategy_id} (新增)

```python
@router.get("/{exchange}/{strategy_id}")
def get_strategy_detail(exchange: str, strategy_id: str, mode: str = Query("live")):
    """获取策略详情。包含参数快照和绩效统计。"""
    # 从 SignalEngine 读取策略实例
    # 从 DecisionStore 查询该策略的历史统计
    return ok(data={
        "strategy_id": strategy_id,
        "class_name": "MACrossStrategy",
        "params": {"fast_period": 7, "slow_period": 25},
        "instruments": ["BTCUSDT"],
        "stats": {
            "total_signals": 150,
            "approved": 120,
            "win_rate": 65.0,
            "avg_pnl_pct": 1.2,
        }
    })
```

#### GET /api/v1/strategy/{exchange}/{strategy_id}/signals (新增)

```python
@router.get("/{exchange}/{strategy_id}/signals")
def strategy_signals(
    exchange: str,
    strategy_id: str,
    mode: str = Query("live"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    """获取策略历史信号列表。"""
    node_id = make_node_id(exchange, mode)
    # DecisionStore: SELECT FROM signal_traces WHERE strategy_name=? AND node_id=?
    return ok_list(items=signals, total=total, limit=limit, offset=offset)
```

#### GET /api/v1/strategy/{exchange}/{strategy_id}/audit (新增)

```python
@router.get("/{exchange}/{strategy_id}/audit")
def strategy_audit(exchange: str, strategy_id: str, limit: int = Query(20)):
    """获取策略相关的审计日志。"""
    # 从 audit_logs/*.jsonl 过滤 strategy_id 相关记录
    return ok(data=audit_entries)
```

### 5.7 实时行情模块 (全新)

#### GET /api/v1/market/{exchange}/candles?mode=&symbol=&interval= (新增)

```python
@router.get("/{exchange}/candles")
def get_candles(
    exchange: str,
    symbol: str = Query(..., description="如 BTCUSDT"),
    interval: str = Query("1m", description="1m|5m|15m|1h|4h|1d"),
    mode: str = Query("live"),
):
    """获取缓存中的最新 K 线数据。"""
    node = deps.get_node_or_404(exchange, mode)
    cache = getattr(node, "_cache", None)
    if cache is None:
        return ok(data=[])

    candles = cache.get_candles(symbol, interval)
    return ok(data=[{
        "ts_open": c.ts_open,
        "ts_close": c.ts_close,
        "open": str(c.open),
        "high": str(c.high),
        "low": str(c.low),
        "close": str(c.close),
        "volume": str(c.volume),
    } for c in candles])
```

#### GET /api/v1/market/{exchange}/symbols?mode= (新增)

```python
@router.get("/{exchange}/symbols")
def list_symbols(exchange: str, mode: str = Query("live")):
    """获取当前订阅的交易品种列表。"""
    node = deps.get_node_or_404(exchange, mode)
    symbols = getattr(node, "_symbols", [])
    return ok(data=symbols)
```

#### GET /api/v1/market/{exchange}/status?mode= (新增)

```python
@router.get("/{exchange}/status")
def market_status(exchange: str, mode: str = Query("live")):
    """获取行情连接状态。"""
    node = deps.get_node_or_404(exchange, mode)
    conn_mgr = getattr(node, "_connection_manager", None)
    snap = conn_mgr.snapshot() if conn_mgr else {}
    return ok(data={
        "market_ws": snap.get("market_ws", "unknown"),
        "private_ws": snap.get("private_ws", "unknown"),
        "redis": snap.get("redis", "unknown"),
    })
```

### 5.8 AI 模块

#### POST /api/v1/ai/{exchange}/action/{id}/approve (改造)

改造点: 增加 Tier3 二次确认流程

```python
@router.post("/{exchange}/action/{action_id}/approve")
def approve_action(exchange: str, action_id: str, mode: str = Query("live")):
    """批准 AI 建议操作。Tier3 操作需要二次确认。"""
    node = deps.get_node_or_404(exchange, mode)
    engine = getattr(node, "_ai_autonomy", None)
    if engine is None:
        raise HTTPException(status_code=503, detail="AI engine not running")

    ok_result = engine._actuator.approve(action_id)
    if not ok_result:
        raise HTTPException(status_code=404, detail=f"Action '{action_id}' not found or already resolved")

    # 审计日志
    audit_logger.log(
        actor="user",
        actor_type=ActorType.USER,
        event_type=AuditEventType.AI_ACTION,
        node_id=make_node_id(exchange, mode),
        data={"action_id": action_id, "approved": True},
    )

    return ok(data={"action_id": action_id, "approved": True})
```

#### POST /api/v1/ai/{exchange}/action/{id}/reject (改造)

```python
class RejectRequest(BaseModel):
    reason: str                      # 必填

@router.post("/{exchange}/action/{action_id}/reject")
def reject_action(exchange: str, action_id: str, req: RejectRequest, mode: str = Query("live")):
    """拒绝 AI 建议操作。reason 必填。"""
    # ...
```

#### GET /api/v1/ai/{exchange}/pending?mode= (新增)

```python
@router.get("/{exchange}/pending")
def pending_actions(exchange: str, mode: str = Query("live")):
    """获取待处理的 AI 建议列表。"""
    node = deps.get_node_or_404(exchange, mode)
    engine = getattr(node, "_ai_autonomy", None)
    if engine is None:
        return ok(data=[])

    actions = engine.pending_actions()
    return ok(data=[{
        "action_id": a.action_id,
        "tier": a.tier,
        "action_type": a.action_type,
        "reasoning": a.reasoning,
        "created_at_ms": a.created_at_ms,
        "expires_at_ms": a.expires_at_ms,
        "age_s": a.age_s(),
    } for a in actions])
```

#### POST /api/v1/ai/{exchange}/chat?mode= (新增)

```python
class ChatRequest(BaseModel):
    message: str
    session_id: str | None = None    # 为空则创建新会话

@router.post("/{exchange}/chat")
def ai_chat(exchange: str, mode: str = Query("live"), req: ChatRequest):
    """与 AI 交易员对话。懒加载，首次调用初始化 LLM。"""
    node = deps.get_node_or_404(exchange, mode)
    # v1: 使用内存缓存，不持久化
    # 将 node 状态 + 风控数据 + 持仓信息作为 system prompt 上下文
    return ok(data={
        "session_id": session_id,
        "reply": "Based on current positions...",
        "tool_calls": [],       # AI 是否调用了工具
    })
```

#### GET /api/v1/ai/{exchange}/chat/history?mode=&limit= (新增)

```python
@router.get("/{exchange}/chat/history")
def chat_history(exchange: str, mode: str = Query("live"), limit: int = Query(50)):
    """获取聊天历史。v1 从内存缓存读取。"""
    # v1: 内存缓存，进程重启后丢失
    return ok(data=messages)
```

#### GET /api/v1/ai/{exchange}/patrol/latest?mode= (新增)

```python
@router.get("/{exchange}/patrol/latest")
def latest_patrol(exchange: str, mode: str = Query("live")):
    """获取最近一次 AI 巡检报告。"""
    node = deps.get_node_or_404(exchange, mode)
    engine = getattr(node, "_ai_autonomy", None)
    if engine is None:
        return ok(data=None)

    # 从 AIObserver 读取最近巡检结果
    return ok(data={
        "timestamp_ms": 1740481920000,
        "anomalies": [],
        "suggestions": [],
        "risk_assessment": "normal",
    })
```

### 5.9 横切模块

#### GET /api/v1/audit?node_id=&actor_type=&event_type= (新增)

```python
@router.get("")
def list_audit_logs(
    node_id: str | None = Query(None),
    actor_type: str | None = Query(None),    # ActorType 枚举值
    event_type: str | None = Query(None),    # AuditEventType 枚举值
    start_ms: int | None = Query(None),
    end_ms: int | None = Query(None),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    """查询审计日志。从 JSONL 文件读取。"""
    # 1. 确定日期范围 → 对应的 JSONL 文件
    # 2. 逐行读取 + JSON 解析 + 过滤
    # 3. 注意性能: 大文件可用 mmap 或倒序读取
    return ok_list(items=logs, total=total, limit=limit, offset=offset)
```

---

## 6. WebSocket 协议规范

### 6.1 连接与握手

```
ws://host:port/ws
```

无需额外握手参数。认证通过 API Key 在初始 HTTP 升级请求中传递（如果配置了 `ZTRADE_API_KEY`）。

### 6.2 快照消息 (2s 间隔)

```json
{
    "type": "snapshot",
    "ts": 1740481920000,
    "data": {
        "nodes": [
            {
                "node_id": "binance_live",
                "exchange": "binance",
                "mode": "live",
                "state": "RUNNING",
                "connections": {
                    "market_ws": "connected",
                    "private_ws": "connected",
                    "redis": "connected"
                },
                "heartbeat_ago_s": 2.3,
                "symbols": ["BTCUSDT", "ETHUSDT"],
                "uptime_s": 86400.5,
                "risk_state": "NORMAL",
                "active_positions": 3,
                "pending_alerts": 0
            }
        ],
        "positions": [
            {
                "position_id": "pos_abc123",
                "instrument_id": "BTCUSDT",
                "strategy_id": "macrossstrategy_BTCUSDT",
                "signal_id": "sig_xyz789",
                "side": "LONG",
                "quantity": "0.5",
                "avg_entry_price": "42500",
                "current_price": "42800",
                "unrealized_pnl": "150",
                "unrealized_pnl_pct": "0.35%",
                "bracket": {
                    "tp_price": "45000",
                    "tp_order_id": "tp_123",
                    "tp_status": "ACTIVE",
                    "sl_price": "40000",
                    "sl_order_id": "sl_456",
                    "sl_status": "ACTIVE",
                    "distance_to_tp_pct": "5.15%",
                    "distance_to_sl_pct": "6.54%",
                    "risk_level": "low"
                }
            }
        ],
        "portfolio": {
            "total_equity": "10150",
            "unrealized_pnl": "150",
            "realized_pnl_today": "50",
            "positions_count": 3,
            "margin_usage_pct": "65%",
            "daily_pnl_pct": "0.50%",
            "pending_alerts_count": 1,
            "pending_ai_suggestions_count": 0
        }
    }
}
```

### 6.3 事件推送 (实时)

目前仅 `alert` 事件通过 Pub/Sub 实时推送:

```json
{
    "type": "event",
    "event_type": "alert",
    "ts": 1740481925000,
    "node_id": "binance_live",
    "data": {
        "alert_id": "alert_def456",
        "ts": 1740481925000,
        "node_id": "binance_live",
        "type": "risk_trigger",
        "severity": "critical",
        "message": "Daily loss circuit breaker triggered (R1)",
        "context": {
            "current_daily_loss_pct": "-5.2%",
            "threshold": "-5.0%",
            "affected_positions": 3
        },
        "suggested_action": "Review risk parameters and resume manually"
    }
}
```

AI 建议事件也通过 WebSocket 推送:

```json
{
    "type": "event",
    "event_type": "ai_suggestion",
    "ts": 1740481930000,
    "node_id": "binance_live",
    "data": {
        "action_id": "act_123",
        "tier": 2,
        "action_type": "PAUSE_STRATEGY",
        "reasoning": "High rejection rate detected for MACrossStrategy",
        "expires_at_ms": 1740482230000
    }
}
```

### 6.4 客户端心跳

```json
// 客户端 → 服务端
{"type": "ping"}

// 服务端 → 客户端
{"type": "pong", "ts": 1740481920000}
```

### 6.5 WS 快照构建改造

```python
def _build_snapshot() -> dict:
    """改造后的快照构建器。"""
    nodes = []
    positions = []
    portfolio = {
        "total_equity": "0",
        "unrealized_pnl": "0",
        "realized_pnl_today": "0",
        "positions_count": 0,
        "margin_usage_pct": "0%",
        "daily_pnl_pct": "0%",
        "pending_alerts_count": 0,
        "pending_ai_suggestions_count": 0,
    }

    for node_id, node in deps._node_registry.items():
        exchange, mode = parse_node_id(node_id)

        # 节点状态 (从 Registry + Redis)
        conn_mgr = getattr(node, "_connection_manager", None)
        snap = conn_mgr.snapshot() if conn_mgr else {}
        risk_engine = getattr(node, "_risk_engine", None)
        risk_state = "UNKNOWN"
        if risk_engine:
            state = getattr(risk_engine, "_state", None)
            risk_state = state.value if hasattr(state, "value") else str(state)

        start_time = getattr(node, "_start_time", None)
        uptime = (time.time() - start_time) if start_time else None
        symbols = getattr(node, "_symbols", [])

        # 活跃持仓数
        pf = getattr(node, "_portfolio", None)
        pos_map = pf.get_all_positions() if pf and hasattr(pf, "get_all_positions") else {}

        nodes.append({
            "node_id": node_id,
            "exchange": exchange,
            "mode": mode.value,
            "state": node.state.value,
            "connections": snap,
            "heartbeat_ago_s": _calc_heartbeat_ago(node),
            "symbols": symbols,
            "uptime_s": round(uptime, 1) if uptime else None,
            "risk_state": risk_state,
            "active_positions": len(pos_map),
            "pending_alerts": 0,  # 从 alert_history 统计
        })

        # 持仓 (含 bracket)
        cache = getattr(node, "_cache", None)
        for key, pos in pos_map.items():
            strategy_id, instrument_id = key.split(":", 1)
            # ... 构建含 bracket 的持仓数据 ...
            positions.append(pos_data)

        # Portfolio 汇总
        if cache:
            account = cache.get_account() or {}
            # ... 汇总 equity, pnl 等 ...

    return {
        "type": "snapshot",
        "ts": int(time.time() * 1000),
        "data": {
            "nodes": nodes,
            "positions": positions,
            "portfolio": portfolio,
        },
    }
```

---

## 7. Redis → WebSocket Alert Bridge

### 7.1 新建 AlertBridge

```python
"""ztrade/webapi/alert_bridge.py — Redis Pub/Sub 到 WebSocket 的桥接（新建）"""

import asyncio
import json
import logging
import threading
import time
import uuid
from typing import Any

logger = logging.getLogger(__name__)


class AlertBridge:
    """监听 Redis pub:{node_id}:alert 频道，将告警转发到 WebSocket。

    同时写入 alert_history 表。

    生命周期:
    - app startup → start()
    - app shutdown → stop()
    """

    def __init__(self, redis_client: Any, ws_manager: Any, alert_store: Any = None):
        self._redis = redis_client
        self._ws_manager = ws_manager
        self._alert_store = alert_store
        self._pubsub = None
        self._thread: threading.Thread | None = None
        self._running = False

    def start(self, node_ids: list[str]) -> None:
        """订阅所有已知节点的告警频道。"""
        if not self._redis:
            logger.warning("AlertBridge: No Redis client, skipping")
            return

        self._pubsub = self._redis.pubsub()
        channels = [f"pub:{nid}:alert" for nid in node_ids]
        if not channels:
            logger.info("AlertBridge: No node_ids to subscribe")
            return

        self._pubsub.subscribe(*channels)
        self._running = True
        self._thread = threading.Thread(target=self._listen_loop, daemon=True)
        self._thread.start()
        logger.info("AlertBridge started, subscribing to %d channels", len(channels))

    def stop(self) -> None:
        self._running = False
        if self._pubsub:
            self._pubsub.unsubscribe()
            self._pubsub.close()
        if self._thread:
            self._thread.join(timeout=5)

    def _listen_loop(self) -> None:
        """Redis Pub/Sub 监听循环（在后台线程运行）。"""
        while self._running:
            try:
                msg = self._pubsub.get_message(timeout=1.0)
                if msg and msg["type"] == "message":
                    self._handle_alert(msg)
            except Exception:
                logger.exception("AlertBridge listen error")
                time.sleep(1)

    def _handle_alert(self, msg: dict) -> None:
        """处理收到的告警消息。"""
        try:
            data = json.loads(msg["data"])
            channel = msg["channel"]
            if isinstance(channel, bytes):
                channel = channel.decode()

            # 提取 node_id: pub:{node_id}:alert → node_id
            parts = channel.split(":")
            node_id = parts[1] if len(parts) >= 3 else "unknown"

            # 生成 alert_id (如果消息中没有)
            if "alert_id" not in data:
                data["alert_id"] = f"alert_{uuid.uuid4().hex[:12]}"

            # 实时生成 context 和 suggested_action (不持久化)
            context = self._generate_context(data)
            suggested_action = self._generate_suggestion(data)

            # 写入 alert_history 表 (不含 context, suggested_action)
            if self._alert_store:
                self._alert_store.save_alert(data)

            # WebSocket 推送 (含 context, suggested_action)
            ws_event = {
                "type": "event",
                "event_type": "alert",
                "ts": int(time.time() * 1000),
                "node_id": node_id,
                "data": {
                    **data,
                    "context": context,
                    "suggested_action": suggested_action,
                },
            }

            # 从后台线程调度到 asyncio 事件循环
            asyncio.run_coroutine_threadsafe(
                self._ws_manager.broadcast(ws_event),
                asyncio.get_event_loop(),
            )

        except Exception:
            logger.exception("AlertBridge: failed to handle alert")

    def _generate_context(self, data: dict) -> dict:
        """根据告警类型实时生成上下文信息。"""
        alert_type = data.get("type", "")
        if alert_type == "risk_trigger":
            return {"rule": data.get("rule_id"), "threshold": data.get("threshold")}
        elif alert_type == "data_stale":
            return {"symbol": data.get("symbol"), "stale_seconds": data.get("stale_seconds")}
        return {}

    def _generate_suggestion(self, data: dict) -> str:
        """根据告警类型实时生成建议操作。"""
        alert_type = data.get("type", "")
        suggestions = {
            "risk_trigger": "Review risk parameters and resume manually",
            "data_stale": "Check market data connection",
            "node_degraded": "Check network connectivity and restart node",
            "order_failed": "Review order parameters and retry",
        }
        return suggestions.get(alert_type, "Review and take appropriate action")
```

---

## 8. 审计日志

### 8.1 AuditLogger

```python
"""ztrade/webapi/audit_logger.py — JSONL 审计日志写入器（新建）"""

import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

AUDIT_LOG_DIR = Path("data/audit_logs")


class AuditLogger:
    """写入 JSONL 格式审计日志。

    文件按日期分割: data/audit_logs/2026-02-27.jsonl
    每行一条 JSON 记录，ELK 友好。
    """

    def __init__(self, log_dir: Path | str = AUDIT_LOG_DIR):
        self._log_dir = Path(log_dir)
        self._log_dir.mkdir(parents=True, exist_ok=True)
        self._current_date: str = ""
        self._current_file = None

    def log(
        self,
        actor: str,
        actor_type: str,
        event_type: str,
        node_id: str,
        reason: str = "",
        **kwargs: Any,
    ) -> None:
        """写入一条审计日志。"""
        timestamp_ms = int(time.time() * 1000)
        entry = {
            "timestamp_ms": timestamp_ms,
            "actor": actor,
            "actor_type": actor_type,
            "event_type": event_type,
            "node_id": node_id,
            "reason": reason,
            **kwargs,
        }

        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if today != self._current_date:
            self._rotate(today)

        try:
            line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
            self._current_file.write(line + "\n")
            self._current_file.flush()
        except Exception:
            logger.exception("Failed to write audit log")

    def read(
        self,
        start_ms: int | None = None,
        end_ms: int | None = None,
        node_id: str | None = None,
        actor_type: str | None = None,
        event_type: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[dict], int]:
        """读取审计日志。返回 (items, total)。"""
        # 确定日期范围对应的文件
        files = sorted(self._log_dir.glob("*.jsonl"), reverse=True)
        results = []
        total = 0

        for f in files:
            with open(f) as fh:
                for line in fh:
                    try:
                        entry = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                    ts = entry.get("timestamp_ms", 0)
                    if start_ms and ts < start_ms:
                        continue
                    if end_ms and ts > end_ms:
                        continue
                    if node_id and entry.get("node_id") != node_id:
                        continue
                    if actor_type and entry.get("actor_type") != actor_type:
                        continue
                    if event_type and entry.get("event_type") != event_type:
                        continue

                    total += 1
                    if total > offset and len(results) < limit:
                        results.append(entry)

        return results, total

    def _rotate(self, date_str: str) -> None:
        """日期切换时轮转文件。"""
        if self._current_file:
            self._current_file.close()
        filepath = self._log_dir / f"{date_str}.jsonl"
        self._current_file = open(filepath, "a", encoding="utf-8")
        self._current_date = date_str

    def close(self) -> None:
        if self._current_file:
            self._current_file.close()


# 全局单例
audit_logger = AuditLogger()
```

### 8.2 审计日志格式

```jsonl
{"timestamp_ms":1740481920000,"actor":"user@web","actor_type":"user","event_type":"config_change","node_id":"binance_live","change":{"key":"max_daily_loss_pct","old_value":"5.0","new_value":"3.0"},"reason":"Risk reduction after drawdown"}
{"timestamp_ms":1740481930000,"actor":"ai:tier2","actor_type":"ai","event_type":"command","node_id":"binance_live","command":"PAUSE_STRATEGY","strategy_id":"macrossstrategy_btcusdt","reason":"High rejection rate","status":"PENDING"}
{"timestamp_ms":1740481940000,"actor":"user@web","actor_type":"user","event_type":"manual_close","node_id":"binance_live","symbol":"BTCUSDT","strategy_id":"macro_btc","reason":"Take profit manually"}
{"timestamp_ms":1740481950000,"actor":"user@web","actor_type":"user","event_type":"risk_override","node_id":"binance_live","action":"resume","reason":"Market stabilized"}
```

---

## 9. deps.py 改造

### 9.1 核心变更

```python
"""ztrade/webapi/deps.py — 改造后"""

from __future__ import annotations

import json
import time
from typing import Any, Optional

from fastapi import HTTPException

from ztrade.core.node_id import make_node_id, parse_node_id
from ztrade.webapi.schemas import ConnectionSnapshot, NodeStatus

# ---------------------------------------------------------------------------
# Global singletons
# ---------------------------------------------------------------------------

_redis_client: Optional[Any] = None
_node_registry: dict[str, Any] = {}   # key 从 exchange → node_id


def configure(redis_client: Optional[Any] = None, nodes: Optional[dict] = None) -> None:
    global _redis_client, _node_registry
    if redis_client is not None:
        _redis_client = redis_client
    if nodes:
        _node_registry.update(nodes)


def register_node(node_id: str, node: Any) -> None:
    """注册节点。key = node_id (如 'binance_live')。"""
    _node_registry[node_id] = node


def unregister_node(node_id: str) -> None:
    _node_registry.pop(node_id, None)


# ---------------------------------------------------------------------------
# 节点查找 (核心改造)
# ---------------------------------------------------------------------------

def get_node_or_404(exchange: str, mode: str = "live") -> Any:
    """通过 exchange + mode 查找节点。所有 API 路由调用此方法。"""
    node_id = make_node_id(exchange, mode)
    node = _node_registry.get(node_id)
    if node is None:
        raise HTTPException(
            status_code=404,
            detail=f"Node '{node_id}' not found or not running in this process",
        )
    return node


def send_redis_command(node_id: str, command: dict) -> bool:
    """Push command to Redis cmd:{node_id} list."""
    redis = _redis_client
    if redis is None:
        return False
    try:
        from ztrade.infra.cache import CacheKey
        key = CacheKey.cmd(node_id)
        redis.rpush(key, json.dumps(command))
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# 状态读取 (改造: exchange → node_id)
# ---------------------------------------------------------------------------

def list_nodes() -> list[NodeStatus]:
    """Return status for all known nodes."""
    statuses: list[NodeStatus] = []
    redis = _redis_client

    for node_id, node in _node_registry.items():
        exchange, mode = parse_node_id(node_id)
        conn_mgr = getattr(node, "_connection_manager", None)
        snap_data = conn_mgr.snapshot() if conn_mgr else {}
        snap = ConnectionSnapshot(
            market_ws=snap_data.get("market_ws", "unknown"),
            private_ws=snap_data.get("private_ws", "unknown"),
            redis=snap_data.get("redis", "unknown"),
        )
        start_time = getattr(node, "_start_time", None)
        uptime = (time.time() - start_time) if start_time else None
        symbols = getattr(node, "_symbols", [])

        # Risk state
        risk_engine = getattr(node, "_risk_engine", None)
        risk_state = "UNKNOWN"
        if risk_engine:
            state = getattr(risk_engine, "_state", None)
            risk_state = state.value if hasattr(state, "value") else str(state)

        # Active positions count
        pf = getattr(node, "_portfolio", None)
        pos_count = len(pf.get_all_positions()) if pf and hasattr(pf, "get_all_positions") else 0

        statuses.append(NodeStatus(
            node_id=node_id,
            exchange=exchange,
            state=node.state.value,
            mode=mode.value,
            connections=snap,
            symbols=symbols,
            uptime_s=round(uptime, 1) if uptime is not None else None,
            risk_state=risk_state,
            active_positions=pos_count,
        ))

    # Redis-discovered nodes (not in-process)
    if redis:
        try:
            known_ids = {s.node_id for s in statuses}
            for key in redis.scan_iter("state:*"):
                key_str = key.decode() if isinstance(key, bytes) else key
                # state:{node_id} — 不含子key (account, position等)
                parts = key_str.split(":")
                if len(parts) == 2:
                    nid = parts[1]
                    if nid not in known_ids:
                        ns = _redis_node_status(redis, nid)
                        if ns:
                            statuses.append(ns)
        except Exception:
            pass

    return statuses
```

---

## 10. 前端降级策略

### 10.1 两级降级机制

```
正常模式 (WebSocket connected)
  │
  ▼ WebSocket 断线
  │
  ├─ 第一级降级 (0-30s):
  │   ├─ 冻结最后一帧 snapshot 数据
  │   ├─ 显示橙色 banner: "连接中断，数据可能延迟"
  │   ├─ 开始轮询: GET /nodes (3s) + GET /alerts?since_ms=X (5s)
  │   └─ 持续尝试重连 WebSocket
  │
  ├─ 第二级降级 (>30s):
  │   ├─ 显示红色 banner: "连接不稳定，数据延迟中"
  │   ├─ 扩大轮询: GET /positions (5s)
  │   ├─ 降低 GET /nodes 频率到 5s
  │   └─ 继续尝试重连
  │
  └─ 重连成功:
      ├─ 停止所有轮询
      ├─ 隐藏 banner
      └─ 等待第一个 snapshot 自动同步所有数据
```

### 10.2 前端 Composable 设计

```typescript
// composables/useWebSocket.ts
export function useWebSocket() {
    const wsStore = useWSStore()
    const degraded = ref(false)
    const degradeLevel = ref(0)      // 0=normal, 1=first, 2=second

    let pollTimers: number[] = []

    function handleDisconnect() {
        degraded.value = true
        degradeLevel.value = 1
        showBanner('连接中断，数据可能延迟', 'warning')

        // 第一级降级轮询
        pollTimers.push(setInterval(() => fetchNodes(), 3000))
        pollTimers.push(setInterval(() => fetchAlerts(), 5000))

        // 30s 后进入第二级
        setTimeout(() => {
            if (!wsStore.connected) {
                degradeLevel.value = 2
                showBanner('连接不稳定，数据延迟中', 'error')
                pollTimers.push(setInterval(() => fetchPositions(), 5000))
            }
        }, 30000)
    }

    function handleReconnect() {
        pollTimers.forEach(clearInterval)
        pollTimers = []
        degraded.value = false
        degradeLevel.value = 0
        hideBanner()
    }

    return { degraded, degradeLevel, handleDisconnect, handleReconnect }
}
```

---

## 11. 代码框架 — 新建文件

### 11.1 新建路由文件

| 文件 | 路由前缀 | 端点数 |
|------|---------|--------|
| `ztrade/webapi/routes/alerts.py` | /alerts | 3 |
| `ztrade/webapi/routes/strategy.py` | /strategy | 4 |
| `ztrade/webapi/routes/market.py` | /market | 3 |
| `ztrade/webapi/routes/audit.py` | /audit | 1 |
| `ztrade/webapi/routes/system.py` | /system | 1 |

### 11.2 新建基础设施文件

| 文件 | 职责 |
|------|------|
| `ztrade/webapi/response.py` | 统一响应包装 ApiResponse |
| `ztrade/webapi/alert_bridge.py` | Redis Pub/Sub → WebSocket 桥接 |
| `ztrade/webapi/audit_logger.py` | JSONL 审计日志写入/读取 |

### 11.3 app.py 改造

```python
# 新增路由注册
from ztrade.webapi.routes import alerts, strategy, market, audit, system

app.include_router(alerts.router,    prefix=_API_PREFIX, dependencies=_auth_deps)
app.include_router(strategy.router,  prefix=_API_PREFIX, dependencies=_auth_deps)
app.include_router(market.router,    prefix=_API_PREFIX, dependencies=_auth_deps)
app.include_router(audit.router,     prefix=_API_PREFIX, dependencies=_auth_deps)
app.include_router(system.router,    prefix=_API_PREFIX, dependencies=_auth_deps)

# 新增全局异常处理器
@app.exception_handler(HTTPException)
async def http_exception_handler(request, exc):
    return JSONResponse(
        status_code=exc.status_code,
        content={"code": exc.status_code, "message": exc.detail, "data": None},
    )

# 新增 lifespan: 启动/停止 AlertBridge
@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Z-Trade WebAPI starting up")
    # 启动 AlertBridge
    if deps._redis_client and deps._node_registry:
        alert_bridge.start(list(deps._node_registry.keys()))
    yield
    # 停止 AlertBridge
    alert_bridge.stop()
    audit_logger.close()
    logger.info("Z-Trade WebAPI shutting down")
```

---

## 12. 改动文件清单

### 步骤 1: 新建文件 (无风险)

| 文件 | 操作 | 说明 |
|------|------|------|
| `ztrade/webapi/response.py` | **新建** | 统一响应包装 ok/ok_list/err |
| `ztrade/webapi/alert_bridge.py` | **新建** | Redis→WS 告警桥接 |
| `ztrade/webapi/audit_logger.py` | **新建** | JSONL 审计日志 |
| `ztrade/webapi/routes/alerts.py` | **新建** | 告警相关 3 个端点 |
| `ztrade/webapi/routes/strategy.py` | **新建** | 策略相关 4 个端点 |
| `ztrade/webapi/routes/market.py` | **新建** | 行情相关 3 个端点 |
| `ztrade/webapi/routes/audit.py` | **新建** | 审计查询 1 个端点 |

### 步骤 2: 修改核心依赖

| 文件 | 操作 | 影响范围 |
|------|------|---------|
| `ztrade/webapi/deps.py` | **修改** | registry key: exchange→node_id; get_node_or_404 加 mode 参数; send_redis_command 用 CacheKey |
| `ztrade/webapi/schemas.py` | **修改** | NodeStatus 加 node_id/risk_state/active_positions; PositionOut 加 bracket/signal_id; RiskStatus 加 halted_reason; ConfigUpdateRequest 加 reason |

### 步骤 3: 修改现有路由

| 文件 | 操作 | 改动点 |
|------|------|--------|
| `ztrade/webapi/routes/nodes.py` | **修改** | 加 mode 参数 + 响应包装 |
| `ztrade/webapi/routes/positions.py` | **修改** | 加 mode 参数 + bracket 字段 + signal_id |
| `ztrade/webapi/routes/risk.py` | **修改** | 加 mode 参数 + R1-R8 全部 usage_pct + emergency/resume |
| `ztrade/webapi/routes/config.py` | **修改** | 加 mode 参数 + reason 字段 + 审计日志 |
| `ztrade/webapi/routes/decisions.py` | **修改** | 加 node_id 过滤 + timeline/by-strategy 端点 |
| `ztrade/webapi/routes/ai.py` | **修改** | 加 mode 参数 + pending/chat/patrol 端点 + reject reason 必填 |
| `ztrade/webapi/routes/trades.py` | **修改** | 加 node_id 过滤 + 响应包装 |
| `ztrade/webapi/routes/webhook.py` | **修改** | 加 node_id 路由 |
| `ztrade/webapi/routes/ws.py` | **修改** | 快照增强 (node_id, bracket, risk_state 等) |
| `ztrade/webapi/app.py` | **修改** | 注册新路由 + 异常处理器 + AlertBridge 生命周期 |

---

## 13. 与其他模块的接口约定

| 上游模块 | WebAPI 从其获取 | 使用方式 |
|---------|----------------|---------|
| M01 基础设施 | `CacheKey.*`, `make_node_id()`, `parse_node_id()`, 所有枚举 | 每个端点都使用 |
| M02 DataEngine | `cache.get_candles()` | GET /market/candles |
| M04 RiskEngine | `_risk_engine._state`, `_risk_engine._rules` | GET /risk, WS snapshot |
| M05 ExecutionEngine | 无直接依赖 (通过 cmd 队列间接) | POST /command → CLOSE_POSITION |
| M06 ProtectionEngine | Redis bracket key | GET /positions (bracket 字段) |
| M07 DecisionStore | 只读查询 signal_traces / risk_check_traces / order_intents / alert_history | GET /decisions/*, GET /alerts |
| M08 CommandHandler | `CacheKey.cmd()` | POST /command → Redis RPUSH |

| 下游模块 | WebAPI 提供给它 | 说明 |
|---------|----------------|------|
| M10 前端 | 48 REST API + WebSocket (snapshot + event) | 全部通过 HTTP/WS |

---

## 14. 性能考量

### 14.1 并发目标
- 100+ 并发 WebSocket 客户端
- 2s 快照推送间隔
- HTTP API 响应 < 100ms (P95)
- 审计日志写入 < 1ms

### 14.2 优化策略

| 场景 | 策略 |
|------|------|
| WebSocket 快照构建 | 缓存上一次快照，仅在数据变化时重新构建 |
| DecisionStore 读取 | 只读连接池 (uri=True, mode=ro) |
| Redis SCAN | 使用 SCAN 而非 KEYS，设置 count=100 |
| 审计日志读取 | 倒序读取 JSONL，支持 offset/limit 提前终止 |
| 告警查询 | alert_history 表已有 node_id + status 索引 |

### 14.3 连接池配置

```python
# DecisionStore 只读连接 (WebAPI 专用)
readonly_conn = sqlite3.connect(
    "file:data/decisions.db?mode=ro",
    uri=True,
    timeout=5000,
)

# Redis 连接复用
# WebAPI 与 TradingNode 共享同一个 Redis 连接池
# 不需要额外配置
```

---

## 15. 验证清单

- [ ] 所有 48 个端点可通过 OpenAPI /docs 访问
- [ ] 所有响应格式为 `{code, message, data}`
- [ ] `mode` 参数在所有 `/{exchange}` 端点正常工作
- [ ] WebSocket 快照包含 `node_id`, `bracket`, `risk_state` 字段
- [ ] AlertBridge 正确将 Redis Pub/Sub 转发到 WebSocket
- [ ] 审计日志在写操作后正确写入 JSONL 文件
- [ ] `GET /alerts` 分页查询正常工作
- [ ] `POST /positions/{exchange}/{symbol}/close` 正确发送 CLOSE_POSITION 命令
- [ ] `POST /risk/{exchange}/resume` 需要 `confirm: "CONFIRM"`
- [ ] `PUT /config` 需要 `reason` 字段
- [ ] 前端降级策略: WS 断线后 3s 内开始 HTTP 轮询
- [ ] DecisionStore 只读连接不影响 TradingNode 写入
- [ ] 100 并发 WS 客户端下 CPU 使用率 < 20%
