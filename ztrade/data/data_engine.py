"""DataEngine — K-line caching and distribution with timestamp-aligned aggregation.

Reference: SYSTEM_ARCHITECTURE_v7.md §7.3 (DataEngine)

Responsibilities:
- Receive candle updates from IDataSource adapters (any timeframe)
- Aggregate lower timeframes to higher timeframes (e.g., 1m → 1h)
- Store closed bars in Cache
- Publish CandleEvent on the MessageBus for each completed bar

Topic naming: events.candle.{instrument_id}.{interval}
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import TYPE_CHECKING

from ztrade.core.events.market import CandleEvent
from ztrade.core.interfaces import IClock, IMessageBus
from ztrade.infra.cache import Cache

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)

# Aggregation targets: source_interval -> list of target intervals
# Each target must be a multiple of source and aligned to timestamp boundary
AGGREGATION_TARGETS: dict[str, list[str]] = {
    "1m": ["5m", "15m", "1h"],
}

# Milliseconds per interval (simplified, assumes standard intervals)
INTERVAL_MS: dict[str, int] = {
    "1m": 60_000,
    "5m": 300_000,
    "15m": 900_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}


def _get_bar_start_ms(timestamp_ms: int, interval: str) -> int:
    """Get the aligned start timestamp for a given interval.

    E.g., for 1h interval, aligns to the hour boundary.
    """
    if interval not in INTERVAL_MS:
        return timestamp_ms
    interval_ms = INTERVAL_MS[interval]
    return (timestamp_ms // interval_ms) * interval_ms


def _is_bar_complete(raw_ts_close: int, interval: str) -> bool:
    """Check if a bar is complete based on timestamp boundary.

    A bar is complete when its close timestamp aligns with the interval boundary.
    """
    if interval not in INTERVAL_MS:
        return True
    interval_ms = INTERVAL_MS[interval]
    # Bar is complete if close timestamp is exactly on boundary
    return raw_ts_close % interval_ms == 0


class DataEngine:
    """Caches candles and dispatches closed bars to subscribers.

    Supports timestamp-aligned aggregation from lower to higher timeframes.
    Higher timeframes are aggregated from 1m data with strict boundary alignment.

    Usage:
        engine = DataEngine(clock=clock, bus=bus, cache=cache)
        engine.on_raw_candle(candle_event)  # called by IDataSource adapters
    """

    def __init__(self, clock: IClock, bus: IMessageBus, cache: Cache) -> None:
        self._clock = clock
        self._bus = bus
        self._cache = cache

        # Aggregation buffers: (instrument_id, target_interval) -> partial candle data
        # Stores: dict with 'open', 'high', 'low', 'close', 'volume', 'ts_open', 'count'
        self._agg_buffers: dict[tuple[str, str], dict] = {}

    def on_raw_candle(self, event: CandleEvent) -> None:
        """Process an incoming candle (any timeframe).

        Only closed candles (is_closed=True) are stored in cache and
        published to the MessageBus. Supports aggregation to higher timeframes.
        """
        if not event.is_closed:
            return

        # Store and publish the raw candle
        self._cache.add_candle(event.instrument_id, event.interval, event)
        topic = f"events.candle.{event.instrument_id}.{event.interval}"
        self._bus.publish(topic, event)
        logger.debug(
            "Published %s candle for %s ts=%d",
            event.interval,
            event.instrument_id,
            event.ts_open,
        )

        # Aggregate to higher timeframes if applicable
        targets = AGGREGATION_TARGETS.get(event.interval, [])
        for target_interval in targets:
            self._aggregate(event, target_interval)

    def _aggregate(self, event: CandleEvent, target_interval: str) -> None:
        """Aggregate a 1m candle into higher timeframe bars.

        Uses timestamp boundary alignment:
        - 1h bars align to hour boundaries (ts_open % 3600000 == 0)
        - Data gaps don't cause boundary drift
        """
        key = (event.instrument_id, target_interval)
        interval_ms = INTERVAL_MS.get(target_interval)
        if interval_ms is None:
            return

        # Calculate aligned start time for this candle in target timeframe
        bar_start_ms = _get_bar_start_ms(event.ts_open, target_interval)

        # Initialize or reset buffer if this is a new bar
        buffer = self._agg_buffers.get(key)
        if buffer is None or buffer["ts_open"] != bar_start_ms:
            buffer = {
                "open": event.open,
                "high": event.high,
                "low": event.low,
                "close": event.close,
                "volume": event.volume,
                "ts_open": bar_start_ms,
                "ts_close": bar_start_ms + interval_ms,
                "count": 1,
            }
            self._agg_buffers[key] = buffer
        else:
            # Update existing bar
            buffer["high"] = max(buffer["high"], event.high)
            buffer["low"] = min(buffer["low"], event.low)
            buffer["close"] = event.close
            buffer["volume"] += event.volume
            buffer["count"] += 1

        # Check if bar is complete (close timestamp is on boundary)
        if event.ts_close >= buffer["ts_close"]:
            agg_event = CandleEvent(
                instrument_id=event.instrument_id,
                interval=target_interval,
                open=buffer["open"],
                high=buffer["high"],
                low=buffer["low"],
                close=buffer["close"],
                volume=buffer["volume"],
                ts_open=buffer["ts_open"],
                ts_close=buffer["ts_close"],
                is_closed=True,
            )
            self._cache.add_candle(event.instrument_id, target_interval, agg_event)
            topic = f"events.candle.{event.instrument_id}.{target_interval}"
            self._bus.publish(topic, agg_event)
            logger.debug(
                "Aggregated %s candle for %s ts=%d (from %d 1m bars)",
                target_interval,
                event.instrument_id,
                buffer["ts_open"],
                buffer["count"],
            )
            # Clear buffer for next bar
            del self._agg_buffers[key]

