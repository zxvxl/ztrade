"""DataEngine — K-line aggregation and multi-timeframe distribution.

Reference: SYSTEM_ARCHITECTURE_v7.md §7.3 (DataEngine)

Responsibilities:
- Receive raw (1m) candle updates from IDataSource
- Aggregate closed 1m bars into higher timeframes (5m, 15m, 1h, 4h, 1d)
- Store closed bars in Cache
- Publish CandleEvent on the MessageBus for each completed bar

Topic naming: events.candle.{instrument_id}.{interval}
"""

from __future__ import annotations

import logging
from collections import defaultdict
from decimal import Decimal
from typing import TYPE_CHECKING

from ztrade.core.events.market import CandleEvent, Interval
from ztrade.core.interfaces import IClock, IMessageBus
from ztrade.infra.cache import Cache

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)

# Aggregation map: source interval -> list of target intervals
# 1m bars aggregate into all higher timeframes
_AGGREGATE_TARGETS: dict[str, list[str]] = {
    Interval.M1.value: [
        Interval.M5.value,
        Interval.M15.value,
        Interval.H1.value,
        Interval.H4.value,
        Interval.D1.value,
    ],
}

# How many 1m bars make up each higher timeframe
_BARS_PER_INTERVAL: dict[str, int] = {
    Interval.M5.value: 5,
    Interval.M15.value: 15,
    Interval.H1.value: 60,
    Interval.H4.value: 240,
    Interval.D1.value: 1440,
}


class _PartialBar:
    """Accumulator for building a higher-timeframe bar from 1m bars."""

    __slots__ = ("instrument_id", "interval", "open", "high", "low", "close",
                 "volume", "ts_open", "ts_close", "count", "target_count")

    def __init__(
        self,
        instrument_id: str,
        interval: str,
        first_candle: CandleEvent,
        target_count: int,
    ) -> None:
        self.instrument_id = instrument_id
        self.interval = interval
        self.open: Decimal = first_candle.open
        self.high: Decimal = first_candle.high
        self.low: Decimal = first_candle.low
        self.close: Decimal = first_candle.close
        self.volume: Decimal = first_candle.volume
        self.ts_open: int = first_candle.ts_open
        self.ts_close: int = first_candle.ts_close
        self.count: int = 1
        self.target_count: int = target_count

    def update(self, candle: CandleEvent) -> None:
        if candle.high > self.high:
            self.high = candle.high
        if candle.low < self.low:
            self.low = candle.low
        self.close = candle.close
        self.volume += candle.volume
        self.ts_close = candle.ts_close
        self.count += 1

    @property
    def is_complete(self) -> bool:
        return self.count >= self.target_count

    def to_candle_event(self) -> CandleEvent:
        return CandleEvent(
            instrument_id=self.instrument_id,
            interval=self.interval,
            open=self.open,
            high=self.high,
            low=self.low,
            close=self.close,
            volume=self.volume,
            ts_open=self.ts_open,
            ts_close=self.ts_close,
            is_closed=True,
        )


class DataEngine:
    """Aggregates 1m candles into multi-timeframe bars and dispatches them.

    Usage:
        engine = DataEngine(clock=clock, bus=bus, cache=cache)
        engine.on_raw_candle(candle_event)  # called by IDataSource adapters
    """

    def __init__(self, clock: IClock, bus: IMessageBus, cache: Cache) -> None:
        self._clock = clock
        self._bus = bus
        self._cache = cache
        # _partials[instrument_id][target_interval] -> _PartialBar | None
        self._partials: dict[str, dict[str, _PartialBar | None]] = defaultdict(
            lambda: defaultdict(lambda: None)
        )

    def on_raw_candle(self, event: CandleEvent) -> None:
        """Process an incoming 1m candle.

        Only closed candles (is_closed=True) participate in aggregation.
        All candles (open or closed) are stored in cache and dispatched on
        the 1m topic so strategies can receive live bar updates.
        """
        # Always store in cache and publish for the source interval
        self._cache.add_candle(event.instrument_id, event.interval, event)
        topic = f"events.candle.{event.instrument_id}.{event.interval}"
        self._bus.publish(topic, event)

        # Only aggregate closed candles
        if not event.is_closed:
            return

        targets = _AGGREGATE_TARGETS.get(event.interval)
        if targets is None:
            return

        for target_interval in targets:
            self._aggregate(event, target_interval)

    def _aggregate(self, candle: CandleEvent, target_interval: str) -> None:
        key = self._partials[candle.instrument_id]
        partial = key[target_interval]
        target_count = _BARS_PER_INTERVAL[target_interval]

        if partial is None:
            # Start a new accumulator
            key[target_interval] = _PartialBar(
                candle.instrument_id, target_interval, candle, target_count
            )
        else:
            partial.update(candle)
            if partial.is_complete:
                completed = partial.to_candle_event()
                key[target_interval] = None
                self._cache.add_candle(
                    completed.instrument_id, completed.interval, completed
                )
                topic = f"events.candle.{completed.instrument_id}.{completed.interval}"
                self._bus.publish(topic, completed)
                logger.debug(
                    "Published %s candle for %s ts=%d",
                    target_interval,
                    completed.instrument_id,
                    completed.ts_open,
                )
