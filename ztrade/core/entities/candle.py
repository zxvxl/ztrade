"""Candle (OHLCV bar) entity.

Ref: ADR-018 §10 (Candle Data Lifecycle)
"""

from dataclasses import dataclass
from decimal import Decimal

from ztrade.core.events.market import Interval


@dataclass(frozen=True)
class Candle:
    """A single OHLCV candle bar."""

    instrument_id: str
    interval: Interval
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    ts_open: int   # Bar open timestamp (ms)
    ts_close: int  # Bar close timestamp (ms)
    is_closed: bool
