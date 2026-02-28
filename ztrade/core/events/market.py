"""Market event definitions.

Ref: ADR-018 §4
"""

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Optional


class Interval(str, Enum):
    M1 = "1m"
    M5 = "5m"
    M15 = "15m"
    H1 = "1h"
    H4 = "4h"
    D1 = "1d"


class SignalType(str, Enum):
    LONG = "LONG"
    SHORT = "SHORT"
    EXIT = "EXIT"


@dataclass(frozen=True)
class CandleEvent:
    """K-line / candlestick event."""

    instrument_id: str
    interval: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    ts_open: int
    ts_close: int
    is_closed: bool  # True = closed candle


@dataclass(frozen=True)
class SignalEvent:
    """Trading signal emitted by a strategy."""

    signal_id: str
    strategy_id: str
    instrument_id: str
    signal_type: SignalType
    stop_loss: Optional[Decimal] = None
    ts_event: int
    take_profit: Optional[Decimal] = None
    quantity_hint: Optional[Decimal] = None  # Suggested qty, may be adjusted by risk
