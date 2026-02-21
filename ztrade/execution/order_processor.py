"""OrderProcessor — unified event sourcing entry point for orders.

Reference: ADR-018 §3 (Unified Apply Interface)

Contract:
- Single entry point: process(event) for all order state transitions.
- Works identically in Backtest and Live mode (no branching).
- On OrderInitialized: registers a new Order.
- On all other events: looks up the Order and calls apply(event).
- Syncs resulting order state to Cache.
- Publishes every event to the MessageBus on topic events.order.{strategy_id}.

Idempotency: processing the same event_id twice is a no-op (silently ignored).
"""

from __future__ import annotations

import logging
from typing import Optional

from ztrade.core.entities.order import Order
from ztrade.core.events.order import OrderEvent, OrderInitialized
from ztrade.core.exceptions import InvalidStateTransition
from ztrade.core.interfaces import IMessageBus
from ztrade.infra.cache import Cache

logger = logging.getLogger(__name__)


class OrderProcessor:
    """Applies order events to the Order state machine and syncs to cache/bus.

    Usage:
        processor = OrderProcessor(cache=cache, bus=bus)
        order = processor.process(OrderInitialized(...))
        order = processor.process(OrderSubmitted(...))
        # ...
    """

    def __init__(self, cache: Cache, bus: IMessageBus) -> None:
        self._cache = cache
        self._bus = bus
        # In-memory index: client_order_id → Order (mirrors cache)
        self._orders: dict[str, Order] = {}
        # Deduplicate by event_id
        self._seen_event_ids: set[str] = set()

    def process(self, event: OrderEvent) -> Optional[Order]:
        """Apply an order event.

        Args:
            event: Any OrderEvent subtype.

        Returns:
            The updated Order, or None if the event was a duplicate.

        Raises:
            ValueError: If the order is not found for non-init events.
            InvalidStateTransition: Propagated from Order.apply().
        """
        # Idempotency guard
        if event.event_id in self._seen_event_ids:
            logger.debug("Duplicate event_id=%s ignored", event.event_id)
            return self._orders.get(event.client_order_id)
        self._seen_event_ids.add(event.event_id)

        coid = event.client_order_id

        if isinstance(event, OrderInitialized):
            if coid in self._orders:
                logger.warning(
                    "Order %s already exists; OrderInitialized ignored", coid
                )
                return self._orders[coid]
            order = Order(event)
            self._orders[coid] = order
            self._cache.add_order(coid, order)
            logger.debug("Order %s initialized (strategy=%s)", coid, order.strategy_id)
        else:
            order = self._orders.get(coid)
            if order is None:
                raise ValueError(
                    f"OrderProcessor: order {coid!r} not found for event "
                    f"{type(event).__name__}"
                )
            try:
                order.apply(event)
            except InvalidStateTransition as exc:
                logger.error(
                    "Invalid state transition for order %s: %s", coid, exc
                )
                raise
            self._cache.update_order(coid, order)

        # Publish every event to the bus
        topic = f"events.order.{order.strategy_id}"
        self._bus.publish(topic, event)

        if order.is_closed:
            logger.info(
                "Order %s closed (status=%s)", coid, order.status.value
            )

        return order

    def get_order(self, client_order_id: str) -> Optional[Order]:
        return self._orders.get(client_order_id)

    def get_all_orders(self) -> dict[str, Order]:
        return dict(self._orders)
