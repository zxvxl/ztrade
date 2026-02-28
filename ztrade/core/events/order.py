"""Order event definitions for the event sourcing system.

Ref: ADR-018 §4, §20
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Optional
import uuid


@dataclass(frozen=True)
class OrderEvent:
    """Base class for all order events."""

    event_id: str
    client_order_id: str
    instrument_id: str
    strategy_id: str
    ts_event: int  # Event timestamp (ms)
    ts_init: int  # Event creation timestamp (ms)
    venue_order_id: Optional[str] = None

    @staticmethod
    def gen_id() -> str:
        return str(uuid.uuid4())


@dataclass(frozen=True)
class OrderInitialized(OrderEvent):
    """Order created locally."""

    order_type: str = ""  # MARKET / LIMIT / STOP_MARKET / STOP_LIMIT
    side: str = ""  # BUY / SELL
    quantity: Decimal = Decimal(0)
    price: Optional[Decimal] = None
    stop_price: Optional[Decimal] = None
    time_in_force: str = "GTC"  # GTC / IOC / FOK
    reduce_only: bool = False
    post_only: bool = False
    bracket_id: Optional[str] = None
    parent_order_id: Optional[str] = None
    signal_id: Optional[str] = None  # Track which signal generated this order


@dataclass(frozen=True)
class OrderDenied(OrderEvent):
    """Order denied by risk engine."""

    reason: str = ""


@dataclass(frozen=True)
class OrderSubmitted(OrderEvent):
    """Order submitted to venue."""


@dataclass(frozen=True)
class OrderAccepted(OrderEvent):
    """Order accepted by venue."""

    venue_order_id: Optional[str] = None


@dataclass(frozen=True)
class OrderRejected(OrderEvent):
    """Order rejected by venue."""

    reason: str = ""


@dataclass(frozen=True)
class OrderFilled(OrderEvent):
    """Order filled (full or partial)."""

    trade_id: str = ""
    order_side: str = ""  # BUY / SELL
    last_qty: Decimal = Decimal(0)
    last_px: Decimal = Decimal(0)
    commission: Decimal = Decimal(0)
    position_id: str = ""
    signal_id: Optional[str] = None  # Track which signal generated this order


@dataclass(frozen=True)
class OrderCanceled(OrderEvent):
    """Order canceled."""


@dataclass(frozen=True)
class OrderExpired(OrderEvent):
    """Order expired."""


@dataclass(frozen=True)
class OrderUpdated(OrderEvent):
    """Order modified (quantity or price)."""

    quantity: Optional[Decimal] = None
    price: Optional[Decimal] = None


@dataclass(frozen=True)
class OrderCancelRejected(OrderEvent):
    """Cancel request rejected by venue."""

    reason: str = ""
