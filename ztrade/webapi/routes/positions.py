"""Position query routes."""

from __future__ import annotations

from decimal import Decimal
from fastapi import APIRouter

from ztrade.webapi import deps
from ztrade.webapi.schemas import PositionOut

router = APIRouter(prefix="/positions", tags=["positions"])


def _positions_from_node(node) -> list[PositionOut]:
    portfolio = getattr(node, "_portfolio", None)
    if portfolio is None:
        return []
    out = []
    for key, pos in (portfolio.get_all_positions() if hasattr(portfolio, "get_all_positions") else {}).items():
        strategy_id, instrument_id = key.split(":", 1)
        unrealized = Decimal("0")
        # Try to get last price from cache
        cache = getattr(node, "_cache", None)
        if cache:
            candles = cache.get_candles(instrument_id, "1m")
            if candles:
                last_close = candles[-1].close
                qty = pos.quantity
                if pos.side == "LONG":
                    unrealized = (last_close - pos.avg_entry_price) * qty
                else:
                    unrealized = (pos.avg_entry_price - last_close) * qty
        raw_sl = getattr(pos, "stop_loss", None)
        stop_loss = Decimal(str(raw_sl)) if raw_sl and not callable(raw_sl) else None
        out.append(PositionOut(
            instrument_id=instrument_id,
            strategy_id=strategy_id,
            side=pos.side,
            quantity=pos.quantity,
            avg_entry_price=pos.avg_entry_price,
            unrealized_pnl=unrealized,
            stop_loss=stop_loss,
        ))
    return out


@router.get("", response_model=list[PositionOut])
def list_positions(exchange: str | None = None):
    """List all open positions, optionally filtered by exchange."""
    result: list[PositionOut] = []
    for exch, node in deps._node_registry.items():
        if exchange and exch != exchange:
            continue
        result.extend(_positions_from_node(node))
    return result


@router.get("/{exchange}", response_model=list[PositionOut])
def list_positions_for_exchange(exchange: str):
    """List open positions for a specific exchange."""
    node = deps._node_registry.get(exchange)
    if node is None:
        return []
    return _positions_from_node(node)
