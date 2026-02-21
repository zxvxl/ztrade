"""Signal entity — strategy output before risk validation.

Ref: ADR-018 §4 (SignalEvent)
"""

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Optional


class SignalType(Enum):
    LONG = "LONG"
    SHORT = "SHORT"
    EXIT = "EXIT"


@dataclass(frozen=True)
class Signal:
    """A trading signal emitted by a strategy."""

    signal_id: str
    strategy_id: str
    instrument_id: str
    signal_type: SignalType
    stop_loss: Optional[Decimal] = None
    take_profit: Optional[Decimal] = None
    quantity: Optional[Decimal] = None
    ts: int = 0  # Signal timestamp (ms)
