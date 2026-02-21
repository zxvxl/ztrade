"""Node status and command routes."""

from __future__ import annotations

import uuid
from fastapi import APIRouter, HTTPException

from ztrade.webapi import deps
from ztrade.webapi.schemas import CommandRequest, CommandResponse, NodeStatus

router = APIRouter(prefix="/nodes", tags=["nodes"])


@router.get("", response_model=list[NodeStatus])
def list_nodes():
    """List all trading nodes and their current state."""
    return deps.list_nodes()


@router.get("/{exchange}", response_model=NodeStatus)
def get_node(exchange: str):
    """Get status of a specific trading node."""
    nodes = {n.exchange: n for n in deps.list_nodes()}
    if exchange not in nodes:
        raise HTTPException(status_code=404, detail=f"Node '{exchange}' not found")
    return nodes[exchange]


@router.post("/{exchange}/command", response_model=CommandResponse)
def send_command(exchange: str, req: CommandRequest):
    """Send a control command to a trading node.

    Commands: SHUTDOWN, RESTART, PAUSE, RESUME, PING
    """
    allowed = {"SHUTDOWN", "RESTART", "PAUSE", "RESUME", "PING"}
    cmd_type = req.type.upper()
    if cmd_type not in allowed:
        raise HTTPException(status_code=400, detail=f"Unknown command '{req.type}'. Allowed: {allowed}")

    payload = {
        "type": cmd_type,
        "request_id": req.request_id or str(uuid.uuid4()),
    }

    # Try in-process first
    node = deps._node_registry.get(exchange)
    if node is not None:
        cmd_handler = getattr(node, "_command_handler", None)
        if cmd_handler:
            cmd_handler.inject(payload)
            cmd_handler.poll()
            return CommandResponse(accepted=True, message=f"Command {cmd_type} dispatched in-process")

    # Fallback: Redis queue
    if deps.send_redis_command(exchange, payload):
        return CommandResponse(accepted=True, message=f"Command {cmd_type} queued via Redis")

    raise HTTPException(
        status_code=503,
        detail=f"Node '{exchange}' is not reachable (not in-process and no Redis configured)",
    )
