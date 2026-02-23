"""DataEngine — K-line caching and distribution.

Reference: SYSTEM_ARCHITECTURE_v7.md §7.3 (DataEngine)

Responsibilities:
- Receive candle updates from IDataSource adapters (any timeframe)
- Store closed bars in Cache
- Publish CandleEvent on the MessageBus for each completed bar
- Higher timeframes are subscribed directly from the exchange (no local aggregation)

Topic naming: events.candle.{instrument_id}.{interval}
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from ztrade.core.events.market import CandleEvent
from ztrade.core.interfaces import IClock, IMessageBus
from ztrade.infra.cache import Cache

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)


class DataEngine:
    """Caches candles and dispatches closed bars to subscribers.

    Higher timeframes (5m, 15m, 1H, etc.) are received directly from
    exchange WebSocket subscriptions — no local aggregation.

    Usage:
        engine = DataEngine(clock=clock, bus=bus, cache=cache)
        engine.on_raw_candle(candle_event)  # called by IDataSource adapters
    """

    def __init__(self, clock: IClock, bus: IMessageBus, cache: Cache) -> None:
        self._clock = clock
        self._bus = bus
        self._cache = cache

    def on_raw_candle(self, event: CandleEvent) -> None:
        """Process an incoming candle (any timeframe).

        Only closed candles (is_closed=True) are stored in cache and
        published to the MessageBus.
        """
        if not event.is_closed:
            return

        self._cache.add_candle(event.instrument_id, event.interval, event)
        topic = f"events.candle.{event.instrument_id}.{event.interval}"
        self._bus.publish(topic, event)
        logger.debug(
            "Published %s candle for %s ts=%d",
            event.interval,
            event.instrument_id,
            event.ts_open,
        )

