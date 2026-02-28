"""Position query routes."""

from __future__ import annotations

from decimal import Decimal
from fastapi import APIRouter, Query

from ztrade.core.node_id import make_node_id
from ztrade.webapi import deps
from ztrade.webapi.response import ok
from ztrade.webapi.schemas import PositionOut

router = APIRouter(prefix="/positions", tags=["positions"])


def _positions_from_node(node, node_id: str | None = None) -> list[dict]:
    portfolio = getattr(node, "_portfolio", None)
    if portfolio is None:
        return []

    cache = getattr(node, "_cache", None)
    protection_engine = getattr(node, "_protection_engine", None)

    # Build bracket lookup by position_id
    bracket_map: dict[str, dict] = {}
    if protection_engine and hasattr(protection_engine, "get_all_brackets"):
        for b in protection_engine.get_all_brackets():
            bracket_map[b.get("position_id", "")] = b

    out = []
    pos_map = portfolio.get_all_positions() if hasattr(portfolio, "get_all_positions") else {}
    for key, pos in pos_map.items():
        strategy_id, instrument_id = key.split(":", 1)
        unrealized = Decimal("0")
        current_price = None

        if cache:
            candles = cache.get_candles(instrument_id, "1m")
            if candles:
                last_close = candles[-1].close
                current_price = str(last_close)
                qty = pos.quantity
                if pos.side == "LONG":
                    unrealized = (last_close - pos.avg_entry_price) * qty
                else:
                    unrealized = (pos.avg_entry_price - last_close) * qty

        raw_sl = getattr(pos, "stop_loss", None)
        stop_loss = Decimal(str(raw_sl)) if raw_sl and not callable(raw_sl) else None

        # Build bracket info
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

        # Unrealized PnL percentage
        unrealized_pnl_pct = None
        if pos.avg_entry_price and pos.quantity and pos.avg_entry_price > 0:
            cost = pos.avg_entry_price * pos.quantity
            if cost > 0:
                unrealized_pnl_pct = f"{float(unrealized / cost * 100):.2f}%"

        signal_id = getattr(pos, "signal_id", None)

        out.append({
            "position_id": str(position_id),
            "instrument_id": instrument_id,
            "strategy_id": strategy_id,
            "signal_id": signal_id,
            "side": pos.side,
            "quantity": str(pos.quantity),
            "avg_entry_price": str(pos.avg_entry_price),
            "current_price": current_price,
            "unrealized_pnl": str(unrealized),
            "unrealized_pnl_pct": unrealized_pnl_pct,
            "stop_loss": str(stop_loss) if stop_loss else None,
            "bracket": bracket_info,
        })
    return out


@router.get("")
def list_positions(exchange: str | None = None, mode: str = Query("live")):
    """List all open positions, optionally filtered by exchange."""
    result: list[dict] = []
    for node_id, node in deps._node_registry.items():
        if exchange:
            # Match by exchange prefix or exact node_id
            ex_part = node_id.rsplit("_", 1)[0] if "_" in node_id else node_id
            if ex_part != exchange and node_id != exchange:
                continue
        result.extend(_positions_from_node(node, node_id))
    return ok(data=result)


@router.get("/{exchange}")
def list_positions_for_exchange(exchange: str, mode: str = Query("live")):
    """List open positions for a specific exchange."""
    node = deps.get_node_or_404(exchange, mode)
    node_id = make_node_id(exchange, mode)
    positions = _positions_from_node(node, node_id)
    return ok(data=positions)
