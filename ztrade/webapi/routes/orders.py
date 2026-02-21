"""Order history routes."""

from __future__ import annotations

from fastapi import APIRouter

from ztrade.webapi import deps
from ztrade.webapi.schemas import OrderOut

router = APIRouter(prefix="/orders", tags=["orders"])


def _orders_from_node(node) -> list[OrderOut]:
    cache = getattr(node, "_cache", None)
    if cache is None:
        return []
    out = []
    for order in cache.get_all_orders():
        out.append(OrderOut(
            client_order_id=order.client_order_id,
            instrument_id=order.instrument_id,
            strategy_id=order.strategy_id,
            order_type=order.order_type,
            side=order.side,
            quantity=order.quantity,
            price=getattr(order, "price", None),
            status=order.status.value if hasattr(order.status, "value") else str(order.status),
            ts_event=order.ts_event,
        ))
    return out


@router.get("", response_model=list[OrderOut])
def list_orders(exchange: str | None = None, limit: int = 100):
    """List recent orders, optionally filtered by exchange."""
    result: list[OrderOut] = []
    for exch, node in deps._node_registry.items():
        if exchange and exch != exchange:
            continue
        result.extend(_orders_from_node(node))
    # Sort by ts_event desc, limit
    result.sort(key=lambda o: o.ts_event, reverse=True)
    return result[:limit]
