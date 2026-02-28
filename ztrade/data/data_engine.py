"""DataEngine — K-line caching and distribution with timestamp-aligned aggregation.

Reference: SYSTEM_ARCHITECTURE_v7.md §7.3 (DataEngine)

Responsibilities:
- Receive candle updates from IDataSource adapters (any timeframe)
- Aggregate lower timeframes to higher timeframes (e.g., 1m → 1h)
- Store closed bars in Cache (L1 memory) and Redis (L2, optional)
- Write ts_close to Redis candle HASH for data freshness detection (I-04)
- Publish CandleEvent on the MessageBus for each completed bar

Topic naming: events.candle.{instrument_id}.{interval}
"""

from __future__ import annotations

import logging
import time
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from ztrade.core.events.market import CandleEvent
from ztrade.core.interfaces import IClock, IMessageBus
from ztrade.infra.cache import Cache, CacheKey

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)

# Buffer cleanup constants
_BUFFER_MAX_AGE_MS = 60 * 60 * 1000  # 1 hour
_BUFFER_CLEANUP_INTERVAL_MS = 5 * 60 * 1000  # 5 minutes
_MAX_AGG_BUFFERS = 1000  # Maximum number of aggregation buffers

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
        engine = DataEngine(clock=clock, bus=bus, cache=cache,
                            node_id="binance_live", redis_client=redis)
        engine.on_raw_candle(candle_event)  # called by IDataSource adapters
    """

    def __init__(
        self,
        clock: IClock,
        bus: IMessageBus,
        cache: Cache,
        node_id: str = "",
        redis_client: Any | None = None,
    ) -> None:
        self._clock = clock
        self._bus = bus
        self._cache = cache
        self._node_id = node_id
        self._redis = redis_client

        # Aggregation buffers: (instrument_id, target_interval) -> partial candle data
        # Stores: dict with 'open', 'high', 'low', 'close', 'volume', 'ts_open', 'count', 'last_update_ms'
        self._agg_buffers: dict[tuple[str, str], dict] = {}
        self._last_cleanup_ms: int = 0

    def on_raw_candle(self, event: CandleEvent) -> None:
        """Process an incoming candle (any timeframe).

        Only closed candles (is_closed=True) are stored in cache and
        published to the MessageBus. Supports aggregation to higher timeframes.
        """
        if not event.is_closed:
            return

        # L1: Store in memory deque
        self._cache.add_candle(event.instrument_id, event.interval, event)

        # L2: Sync to Redis (latest candle HASH, overwrite)
        self._sync_candle_to_redis(event)

        # Publish to MessageBus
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

    def _sync_candle_to_redis(self, event: CandleEvent) -> None:
        """Write latest candle to Redis HASH (overwrite).

        Key: state:{node_id}:candle:{symbol}:{interval}
        Critical field: ts_close — data freshness detection basis (I-04)
        """
        if self._redis is None or not self._node_id:
            return
        key = CacheKey.candle(self._node_id, event.instrument_id, event.interval)
        try:
            self._redis.hset(key, mapping={
                "open": str(event.open),
                "high": str(event.high),
                "low": str(event.low),
                "close": str(event.close),
                "volume": str(event.volume),
                "ts_open": str(event.ts_open),
                "ts_close": str(event.ts_close),
            })
        except Exception:
            logger.warning(
                "Failed to sync candle %s:%s to Redis",
                event.instrument_id, event.interval,
                exc_info=True,
            )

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

        # Check and cleanup stale buffers periodically
        self._cleanup_stale_buffers()

        # Initialize or reset buffer if this is a new bar
        current_ms = self._clock.timestamp_ms()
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
                "last_update_ms": current_ms,
            }
            self._agg_buffers[key] = buffer
        else:
            # Update existing bar
            buffer["high"] = max(buffer["high"], event.high)
            buffer["low"] = min(buffer["low"], event.low)
            buffer["close"] = event.close
            buffer["volume"] += event.volume
            buffer["count"] += 1
            buffer["last_update_ms"] = current_ms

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
            # L1
            self._cache.add_candle(event.instrument_id, target_interval, agg_event)
            # L2: Redis sync
            self._sync_candle_to_redis(agg_event)
            # Publish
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

    def _cleanup_stale_buffers(self) -> None:
        """Remove stale aggregation buffers to prevent memory leaks.

        Buffers are considered stale if:
        - They haven't been updated for more than _BUFFER_MAX_AGE_MS (1 hour)
        - Total buffer count exceeds _MAX_AGG_BUFFERS (1000)
        """
        current_ms = self._clock.timestamp_ms()

        # Throttle cleanup checks
        if current_ms - self._last_cleanup_ms < _BUFFER_CLEANUP_INTERVAL_MS:
            return
        self._last_cleanup_ms = current_ms

        # Find stale buffers
        stale_keys = []
        for key, buffer in self._agg_buffers.items():
            last_update = buffer.get("last_update_ms", 0)
            if current_ms - last_update > _BUFFER_MAX_AGE_MS:
                stale_keys.append(key)

        # Remove stale buffers
        for key in stale_keys:
            instrument_id, interval = key
            logger.warning(
                "Removing stale aggregation buffer for %s %s (no data for >1 hour)",
                instrument_id, interval
            )
            del self._agg_buffers[key]

        # If still too many buffers, remove oldest ones
        if len(self._agg_buffers) > _MAX_AGG_BUFFERS:
            # Sort by last_update_ms and remove oldest
            sorted_buffers = sorted(
                self._agg_buffers.items(),
                key=lambda x: x[1].get("last_update_ms", 0)
            )
            # Remove oldest 20% to make room
            num_to_remove = len(sorted_buffers) // 5
            for key, _ in sorted_buffers[:num_to_remove]:
                instrument_id, interval = key
                logger.warning(
                    "Removing oldest aggregation buffer for %s %s (buffer limit exceeded)",
                    instrument_id, interval
                )
                del self._agg_buffers[key]

    def get_latest_candle_ts(self, instrument_id: str, interval: str = "1m") -> int | None:
        """Return ts_close of the latest candle for the given instrument (from L1).

        Use case: local data freshness quick check (no Redis query needed).
        """
        candles = self._cache.get_candles(instrument_id, interval, n=1)
        if not candles:
            return None
        latest = candles[-1]
        return getattr(latest, "ts_close", None)
