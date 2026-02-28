"""Node status and command routes."""

from __future__ import annotations

import time
import uuid

from fastapi import APIRouter, HTTPException, Query

from ztrade.core.node_id import make_node_id
from ztrade.webapi import deps
from ztrade.webapi.response import ok, err
from ztrade.webapi.schemas import CommandRequest, CommandResponse, NodeStatus

router = APIRouter(prefix="/nodes", tags=["nodes"])

_ALLOWED_COMMANDS = {
    "SHUTDOWN", "RESTART", "PAUSE", "RESUME", "PING",
    "CLOSE_POSITION", "STOP_STRATEGY",
}


@router.get("")
def list_nodes():
    """List all trading nodes and their current state."""
    nodes = deps.list_nodes()
    items = []
    for n in nodes:
        node_id = f"{n.exchange}_{n.mode}" if n.mode else n.exchange
        items.append({
            "node_id": node_id,
            "exchange": n.exchange,
            "mode": n.mode,
            "state": n.state,
            "connections": {
                "market_ws": n.connections.market_ws,
                "private_ws": n.connections.private_ws,
                "redis": n.connections.redis,
            },
            "heartbeat_ago_s": n.heartbeat_ago_s,
            "symbols": n.symbols,
            "uptime_s": n.uptime_s,
        })
    return ok(data=items)


@router.get("/{exchange}")
def get_node(exchange: str, mode: str = Query("live")):
    """Get status of a specific trading node."""
    node = deps.get_node_or_404(exchange, mode)
    node_id = make_node_id(exchange, mode)

    conn_mgr = getattr(node, "_connection_manager", None)
    snap_data = conn_mgr.snapshot() if conn_mgr else {}

    start_time = getattr(node, "_start_time", None)
    uptime = (time.time() - start_time) if start_time else None
    cfg = getattr(node, "_config", None)
    symbols = getattr(node, "_symbols", None) or (
        getattr(cfg, "symbols", []) if cfg is not None else []
    )

    # Risk state
    risk_engine = getattr(node, "_risk_engine", None)
    risk_state = "UNKNOWN"
    if risk_engine:
        state = getattr(risk_engine, "_state", None)
        risk_state = state.value if hasattr(state, "value") else str(state)

    # Active positions count
    pf = getattr(node, "_portfolio", None)
    pos_count = 0
    if pf and hasattr(pf, "get_all_positions"):
        pos_count = len(pf.get_all_positions())

    return ok(data={
        "node_id": node_id,
        "exchange": exchange,
        "mode": mode,
        "state": node.state.value,
        "connections": {
            "market_ws": snap_data.get("market_ws", "unknown"),
            "private_ws": snap_data.get("private_ws", "unknown"),
            "redis": snap_data.get("redis", "unknown"),
        },
        "heartbeat_ago_s": None,
        "symbols": symbols,
        "uptime_s": round(uptime, 1) if uptime is not None else None,
        "risk_state": risk_state,
        "active_positions": pos_count,
        "pending_alerts": 0,
    })


@router.post("/{exchange}/command")
def send_command(exchange: str, req: CommandRequest, mode: str = Query("live")):
    """Send a control command to a trading node.

    Commands: SHUTDOWN, RESTART, PAUSE, RESUME, PING, CLOSE_POSITION, STOP_STRATEGY
    """
    cmd_type = req.type.upper()
    if cmd_type not in _ALLOWED_COMMANDS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown command '{req.type}'. Allowed: {sorted(_ALLOWED_COMMANDS)}",
        )

    node_id = make_node_id(exchange, mode)
    payload = {
        "type": cmd_type,
        "request_id": req.request_id or str(uuid.uuid4()),
    }

    # Try in-process first
    node = deps._node_registry.get(node_id) or deps._node_registry.get(exchange)
    if node is not None:
        cmd_handler = getattr(node, "_command_handler", None)
        if cmd_handler:
            cmd_handler.inject(payload)
            cmd_handler.poll()
            return ok(data={
                "accepted": True,
                "message": f"Command {cmd_type} dispatched in-process",
            })

    # Fallback: Redis queue
    redis_available = deps.get_redis() is not None
    if redis_available and deps.send_redis_command(node_id, payload):
        return ok(data={
            "accepted": True,
            "message": f"Command {cmd_type} queued via Redis",
        })

    if not redis_available:
        raise HTTPException(
            status_code=503,
            detail=f"Node '{node_id}' not in-process and Redis is not configured",
        )
    raise HTTPException(
        status_code=503,
        detail=f"Node '{node_id}' not in-process and Redis command failed",
    )
