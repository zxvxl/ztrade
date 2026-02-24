"""WebSocket route — real-time event stream."""

from __future__ import annotations

import asyncio
import json
import logging
import time

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ztrade.webapi import deps
from ztrade.webapi.ws_manager import manager

logger = logging.getLogger(__name__)
router = APIRouter(tags=["websocket"])


def _build_snapshot() -> dict:
    """Collect current state from all in-process nodes."""
    nodes = []
    positions = []
    portfolio = {
        "total_equity": 0,
        "unrealized_pnl": 0,
        "realized_pnl_today": 0,
        "positions_count": 0,
    }

    for exchange, node in deps._node_registry.items():
        # Node status
        conn_mgr = getattr(node, "_connection_manager", None)
        snap = conn_mgr.snapshot() if conn_mgr else {}
        nodes.append({
            "exchange": exchange,
            "state": node.state.value,
            "mode": getattr(node, "_mode", "unknown"),
            "connections": snap,
        })

        # Portfolio
        pf = getattr(node, "_portfolio", None)
        cache = getattr(node, "_cache", None)
        if pf and cache:
            account = cache.get_account() or {}
            bal = float(account.get("balance", 0))
            if bal > 0:
                portfolio["total_equity"] += bal
            pos_map = pf.get_all_positions() if hasattr(pf, "get_all_positions") else {}
            portfolio["positions_count"] += len(pos_map)
            for key, pos in pos_map.items():
                strategy_id, instrument_id = key.split(":", 1)
                positions.append({
                    "instrument_id": instrument_id,
                    "strategy_id": strategy_id,
                    "side": pos.side,
                    "quantity": float(pos.quantity),
                    "avg_entry_price": float(pos.avg_entry_price),
                })

    return {
        "type": "snapshot",
        "ts": int(time.time() * 1000),
        "data": {
            "nodes": nodes,
            "positions": positions,
            "portfolio": portfolio,
        },
    }


@router.websocket("/ws")
async def websocket_stream(ws: WebSocket):
    """WebSocket stream — pushes state snapshots every 2 seconds."""
    await manager.connect(ws)
    logger.info("WS client connected (total=%d)", manager.count)
    try:
        # Send initial snapshot immediately
        await manager.send_to(ws, _build_snapshot())

        while True:
            # Wait for client messages (ping/pong) or timeout
            try:
                data = await asyncio.wait_for(ws.receive_text(), timeout=2.0)
                msg = json.loads(data)
                if msg.get("type") == "ping":
                    await manager.send_to(ws, {"type": "pong", "ts": int(time.time() * 1000)})
            except asyncio.TimeoutError:
                pass
            except (json.JSONDecodeError, KeyError):
                pass

            # Push periodic snapshot
            await manager.send_to(ws, _build_snapshot())

    except WebSocketDisconnect:
        logger.info("WS client disconnected")
    except Exception:
        logger.exception("WS error")
    finally:
        manager.disconnect(ws)


async def broadcast_event(event_type: str, data: dict) -> None:
    """Push an event to all connected WebSocket clients."""
    await manager.broadcast({
        "type": "event",
        "event_type": event_type,
        "ts": int(time.time() * 1000),
        "data": data,
    })
