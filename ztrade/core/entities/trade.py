"""Trade entity — immutable record of a single execution.

Ref: ADR-018 §4 (OrderFilled)
"""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Trade:
    """A single trade execution record."""

    trade_id: str
    instrument_id: str
    strategy_id: str
    side: str  # BUY / SELL
    price: Decimal
    quantity: Decimal
    commission: Decimal
    ts: int  # Execution timestamp (ms)
