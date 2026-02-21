"""Position event definitions for the event sourcing system.

Ref: ADR-018 §4, §20.10
"""

from dataclasses import dataclass
from decimal import Decimal

from .order import OrderFilled


@dataclass(frozen=True)
class PositionEvent:
    """Base class for all position events."""

    event_id: str
    position_id: str
    instrument_id: str
    strategy_id: str
    ts_event: int  # Event timestamp (ms)
    ts_init: int  # Event creation timestamp (ms)


@dataclass(frozen=True)
class PositionOpened(PositionEvent):
    """New position opened."""

    side: str = ""  # LONG / SHORT
    quantity: Decimal = Decimal(0)
    avg_entry_price: Decimal = Decimal(0)
    opening_fill: OrderFilled | None = None


@dataclass(frozen=True)
class PositionChanged(PositionEvent):
    """Position quantity or PnL changed."""

    side: str = ""  # LONG / SHORT
    quantity: Decimal = Decimal(0)
    avg_entry_price: Decimal = Decimal(0)
    unrealized_pnl: Decimal = Decimal(0)
    trigger_fill: OrderFilled | None = None


@dataclass(frozen=True)
class PositionClosed(PositionEvent):
    """Position fully closed."""

    realized_pnl: Decimal = Decimal(0)
    closing_fill: OrderFilled | None = None
