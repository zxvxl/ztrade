"""Order history routes."""

from __future__ import annotations

from fastapi import APIRouter, Query

from ztrade.webapi import deps
from ztrade.webapi.response import ok
from ztrade.webapi.schemas import OrderOut

router = APIRouter(prefix="/orders", tags=["orders"])


def _orders_from_node(node) -> list[dict]:
    cache = getattr(node, "_cache", None)
    if cache is None:
        return []
    out = []
    for order in cache.get_all_orders():
        out.append({
            "client_order_id": order.client_order_id,
            "instrument_id": order.instrument_id,
            "strategy_id": order.strategy_id,
            "order_type": order.order_type,
            "side": order.side,
            "quantity": str(order.quantity),
            "price": str(getattr(order, "price", None)) if getattr(order, "price", None) else None,
            "status": order.status.value if hasattr(order.status, "value") else str(order.status),
            "ts_event": getattr(order, "ts_event", None),
        })
    return out


@router.get("")
def list_orders(exchange: str | None = None, mode: str = Query("live"), limit: int = 100):
    """List recent orders, optionally filtered by exchange."""
    result: list[dict] = []
    for node_id, node in deps._node_registry.items():
        if exchange:
            ex_part = node_id.rsplit("_", 1)[0] if "_" in node_id else node_id
            if ex_part != exchange and node_id != exchange:
                continue
        result.extend(_orders_from_node(node))
    # Sort by ts_event desc, limit
    result.sort(key=lambda o: o["ts_event"] or 0, reverse=True)
    return ok(data=result[:limit])
