"""Order entity with event sourcing apply() method.

Ref: ADR-018 §5 (Order), §12 (State Transition Table)
"""

from __future__ import annotations

from decimal import Decimal
from enum import Enum
from typing import Optional

from ztrade.core.exceptions import InvalidStateTransition


class OrderStatus(str, Enum):
    INITIALIZED = "INITIALIZED"
    DENIED = "DENIED"
    SUBMITTED = "SUBMITTED"
    ACCEPTED = "ACCEPTED"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCELED = "CANCELED"
    EXPIRED = "EXPIRED"
    REJECTED = "REJECTED"


# Complete state transition table (ADR-018 §12)
# key: (current_status, event_type_name_str) -> new_status or "DYNAMIC"
ORDER_STATE_TABLE: dict[tuple[OrderStatus, str], OrderStatus | str] = {
    # INITIALIZED
    (OrderStatus.INITIALIZED, "OrderDenied"): OrderStatus.DENIED,
    (OrderStatus.INITIALIZED, "OrderSubmitted"): OrderStatus.SUBMITTED,
    # SUBMITTED
    (OrderStatus.SUBMITTED, "OrderAccepted"): OrderStatus.ACCEPTED,
    (OrderStatus.SUBMITTED, "OrderRejected"): OrderStatus.REJECTED,
    # ACCEPTED
    (OrderStatus.ACCEPTED, "OrderFilled"): "DYNAMIC",
    (OrderStatus.ACCEPTED, "OrderCanceled"): OrderStatus.CANCELED,
    (OrderStatus.ACCEPTED, "OrderExpired"): OrderStatus.EXPIRED,
    (OrderStatus.ACCEPTED, "OrderUpdated"): OrderStatus.ACCEPTED,
    # PARTIALLY_FILLED
    (OrderStatus.PARTIALLY_FILLED, "OrderFilled"): "DYNAMIC",
    (OrderStatus.PARTIALLY_FILLED, "OrderCanceled"): OrderStatus.CANCELED,
    (OrderStatus.PARTIALLY_FILLED, "OrderExpired"): OrderStatus.EXPIRED,
}


class Order:
    """Order entity — state is driven exclusively by apply(event).

    All price and quantity fields use Decimal. Never float.
    """

    def __init__(self, init_event) -> None:  # init_event: OrderInitialized
        self._events: list = [init_event]
        self._status = OrderStatus.INITIALIZED
        self._client_order_id: str = init_event.client_order_id
        self._venue_order_id: Optional[str] = None
        self._instrument_id: str = init_event.instrument_id
        self._strategy_id: str = init_event.strategy_id
        self._side: str = init_event.side
        self._order_type: str = init_event.order_type
        self._quantity: Decimal = init_event.quantity
        self._price: Optional[Decimal] = init_event.price
        self._stop_price: Optional[Decimal] = init_event.stop_price
        self._filled_qty: Decimal = Decimal(0)
        self._avg_px: Decimal = Decimal(0)
        self._total_value: Decimal = Decimal(0)
        self._bracket_id: Optional[str] = init_event.bracket_id
        self._signal_id: Optional[str] = getattr(init_event, 'signal_id', None)

    # -- apply (event sourcing core) ------------------------------------------

    def apply(self, event) -> None:
        """Apply an event to transition order state.

        Raises InvalidStateTransition when the transition is not allowed.
        """
        event_type_name = type(event).__name__
        key = (self._status, event_type_name)

        if key not in ORDER_STATE_TABLE:
            raise InvalidStateTransition(self._status, type(event))

        new_status = ORDER_STATE_TABLE[key]

        # Resolve dynamic fill status
        if new_status == "DYNAMIC":
            new_filled = self._filled_qty + event.last_qty
            if new_filled >= self._quantity:
                new_status = OrderStatus.FILLED
            else:
                new_status = OrderStatus.PARTIALLY_FILLED

        self._status = new_status
        self._events.append(event)

        # Field-specific updates
        if event_type_name == "OrderAccepted":
            self._venue_order_id = event.venue_order_id
        elif event_type_name == "OrderFilled":
            self._total_value += event.last_qty * event.last_px
            self._filled_qty += event.last_qty
            if self._filled_qty > 0:
                self._avg_px = self._total_value / self._filled_qty
        elif event_type_name == "OrderUpdated":
            if event.quantity is not None:
                self._quantity = event.quantity
            if event.price is not None:
                self._price = event.price

    # -- properties ------------------------------------------------------------

    @property
    def client_order_id(self) -> str:
        return self._client_order_id

    @property
    def venue_order_id(self) -> Optional[str]:
        return self._venue_order_id

    @property
    def instrument_id(self) -> str:
        return self._instrument_id

    @property
    def strategy_id(self) -> str:
        return self._strategy_id

    @property
    def side(self) -> str:
        return self._side

    @property
    def order_type(self) -> str:
        return self._order_type

    @property
    def quantity(self) -> Decimal:
        return self._quantity

    @property
    def price(self) -> Optional[Decimal]:
        return self._price

    @property
    def stop_price(self) -> Optional[Decimal]:
        return self._stop_price

    @property
    def filled_qty(self) -> Decimal:
        return self._filled_qty

    @property
    def leaves_qty(self) -> Decimal:
        return self._quantity - self._filled_qty

    @property
    def avg_px(self) -> Decimal:
        return self._avg_px

    @property
    def status(self) -> OrderStatus:
        return self._status

    @property
    def bracket_id(self) -> Optional[str]:
        return self._bracket_id

    @property
    def signal_id(self) -> Optional[str]:
        return self._signal_id

    @property
    def events(self) -> list:
        return list(self._events)

    @property
    def is_closed(self) -> bool:
        return self._status in (
            OrderStatus.FILLED,
            OrderStatus.CANCELED,
            OrderStatus.REJECTED,
            OrderStatus.EXPIRED,
            OrderStatus.DENIED,
        )

    def to_dict(self) -> dict[str, str]:
        """Serialize all order fields to a flat dict (string values) for Redis."""
        return {
            "client_order_id": self._client_order_id,
            "venue_order_id": self._venue_order_id or "",
            "instrument_id": self._instrument_id,
            "strategy_id": self._strategy_id,
            "side": self._side,
            "order_type": self._order_type,
            "quantity": str(self._quantity),
            "price": str(self._price) if self._price else "",
            "stop_price": str(self._stop_price) if self._stop_price else "",
            "filled_qty": str(self._filled_qty),
            "avg_px": str(self._avg_px),
            "status": self._status.value,
            "bracket_id": self._bracket_id or "",
        }

    def __repr__(self) -> str:
        return (
            f"Order(id={self._client_order_id}, "
            f"status={self._status.value}, "
            f"side={self._side}, "
            f"type={self._order_type}, "
            f"qty={self._quantity}, "
            f"filled={self._filled_qty})"
        )
