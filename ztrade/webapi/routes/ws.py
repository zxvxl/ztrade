"""WebSocket route -- real-time event stream."""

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
    """Collect current state from all in-process nodes.

    Enhanced snapshot includes: node_id, bracket data, risk_state, daily_pnl.
    """
    nodes = []
    positions = []
    portfolio = {
        "total_equity": "0",
        "unrealized_pnl": "0",
        "realized_pnl_today": "0",
        "positions_count": 0,
        "margin_usage_pct": "0%",
        "daily_pnl_pct": "0%",
    }

    total_equity = 0.0
    total_unrealized = 0.0

    for node_id, node in deps._node_registry.items():
        # Parse exchange from node_id
        exchange = node_id.rsplit("_", 1)[0] if "_" in node_id else node_id
        mode = getattr(node, "_mode", "unknown")

        # Node status
        conn_mgr = getattr(node, "_connection_manager", None)
        snap = conn_mgr.snapshot() if conn_mgr else {}

        # Risk state
        risk_engine = getattr(node, "_risk_engine", None)
        risk_state = "UNKNOWN"
        daily_pnl_pct = "0%"
        margin_usage_pct = "0%"
        if risk_engine:
            state = getattr(risk_engine, "_state", None)
            risk_state = state.value if hasattr(state, "value") else str(state)
            if hasattr(risk_engine, "get_daily_stats"):
                try:
                    stats = risk_engine.get_daily_stats()
                    daily_pnl_pct = f"{float(stats.get('daily_pnl_pct', 0)) * 100:.2f}%"
                    margin_usage_pct = f"{float(stats.get('margin_usage_pct', 0)) * 100:.2f}%"
                except Exception:
                    pass

        # Uptime
        start_time = getattr(node, "_start_time", None)
        uptime = (time.time() - start_time) if start_time else None
        symbols = getattr(node, "_symbols", [])

        # Portfolio & Positions
        pf = getattr(node, "_portfolio", None)
        cache = getattr(node, "_cache", None)
        protection_engine = getattr(node, "_protection_engine", None)

        pos_map = pf.get_all_positions() if pf and hasattr(pf, "get_all_positions") else {}

        # Build bracket lookup
        bracket_map: dict[str, dict] = {}
        if protection_engine and hasattr(protection_engine, "get_all_brackets"):
            try:
                for b in protection_engine.get_all_brackets():
                    bracket_map[b.get("position_id", "")] = b
            except Exception:
                pass

        nodes.append({
            "node_id": node_id,
            "exchange": exchange,
            "mode": mode if isinstance(mode, str) else str(mode),
            "state": node.state.value,
            "connections": snap,
            "heartbeat_ago_s": None,
            "symbols": symbols,
            "uptime_s": round(uptime, 1) if uptime else None,
            "risk_state": risk_state,
            "active_positions": len(pos_map),
            "pending_alerts": 0,
        })

        if cache:
            account = cache.get_account() or {}
            bal = float(account.get("balance", 0))
            if bal > 0:
                total_equity += bal

        for key, pos in pos_map.items():
            if ":" in key:
                strategy_id, instrument_id = key.split(":", 1)
            else:
                strategy_id, instrument_id = "unknown", key
            current_price = None
            unrealized = 0.0

            if cache:
                candles = cache.get_candles(instrument_id, "1m")
                if candles:
                    last_close = float(candles[-1].close)
                    current_price = str(last_close)
                    qty = float(pos.quantity)
                    entry = float(pos.avg_entry_price)
                    if pos.side == "LONG":
                        unrealized = (last_close - entry) * qty
                    else:
                        unrealized = (entry - last_close) * qty
                    total_unrealized += unrealized

            position_id = getattr(pos, "position_id", key)
            bracket_data = bracket_map.get(str(position_id))
            bracket_info = None
            if bracket_data:
                bracket_info = {
                    "tp_price": bracket_data.get("tp_price") or None,
                    "tp_status": bracket_data.get("tp_status") or None,
                    "sl_price": bracket_data.get("sl_price") or None,
                    "sl_order_id": bracket_data.get("sl_order_id") or None,
                    "sl_status": bracket_data.get("sl_status") or None,
                }

            positions.append({
                "position_id": str(position_id),
                "instrument_id": instrument_id,
                "strategy_id": strategy_id,
                "side": pos.side,
                "quantity": str(pos.quantity),
                "avg_entry_price": str(pos.avg_entry_price),
                "current_price": current_price,
                "unrealized_pnl": str(round(unrealized, 4)),
                "bracket": bracket_info,
            })

        portfolio["positions_count"] += len(pos_map)

    portfolio["total_equity"] = str(round(total_equity, 2))
    portfolio["unrealized_pnl"] = str(round(total_unrealized, 4))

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
    """WebSocket stream -- pushes state snapshots every 2 seconds."""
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
