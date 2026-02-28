"""DataEngine unit tests — covers M02 Redis sync, aggregation, and freshness."""

import pytest
from decimal import Decimal
from unittest.mock import MagicMock

from ztrade.core.events.market import CandleEvent
from ztrade.data.data_engine import DataEngine


def _make_candle(
    instrument_id="BTCUSDT",
    interval="1m",
    ts_open=1740481860000,
    ts_close=1740481920000,
    is_closed=True,
) -> CandleEvent:
    return CandleEvent(
        instrument_id=instrument_id,
        interval=interval,
        open=Decimal("42500"),
        high=Decimal("42800"),
        low=Decimal("42400"),
        close=Decimal("42750"),
        volume=Decimal("100"),
        ts_open=ts_open,
        ts_close=ts_close,
        is_closed=is_closed,
    )


@pytest.fixture
def mock_deps():
    """Build mock dependencies for DataEngine."""
    clock = MagicMock()
    clock.timestamp_ms.return_value = 1740481920000
    bus = MagicMock()
    cache = MagicMock()
    redis = MagicMock()
    return clock, bus, cache, redis


class TestSyncCandleToRedis:
    """Test _sync_candle_to_redis writes correct key and fields."""

    def test_redis_hset_called_with_correct_key_and_fields(self, mock_deps):
        clock, bus, cache, redis = mock_deps
        engine = DataEngine(
            clock=clock, bus=bus, cache=cache,
            node_id="binance_live", redis_client=redis,
        )
        candle = _make_candle()
        engine.on_raw_candle(candle)

        redis.hset.assert_called()
        call_args = redis.hset.call_args
        key = call_args[0][0]
        mapping = call_args[1]["mapping"]

        assert key == "state:binance_live:candle:BTCUSDT:1m"
        assert mapping["open"] == "42500"
        assert mapping["high"] == "42800"
        assert mapping["low"] == "42400"
        assert mapping["close"] == "42750"
        assert mapping["volume"] == "100"
        assert mapping["ts_open"] == "1740481860000"
        assert mapping["ts_close"] == "1740481920000"

    def test_no_node_id_skips_redis(self, mock_deps):
        clock, bus, cache, redis = mock_deps
        engine = DataEngine(
            clock=clock, bus=bus, cache=cache,
            node_id="", redis_client=redis,
        )
        engine.on_raw_candle(_make_candle())
        redis.hset.assert_not_called()


class TestGetLatestCandleTs:
    """Test get_latest_candle_ts reads ts_close from cache."""

    def test_returns_ts_close_from_cache(self, mock_deps):
        clock, bus, cache, redis = mock_deps
        candle = _make_candle()
        cache.get_candles.return_value = [candle]

        engine = DataEngine(
            clock=clock, bus=bus, cache=cache,
            node_id="binance_live", redis_client=redis,
        )
        ts = engine.get_latest_candle_ts("BTCUSDT", "1m")
        assert ts == 1740481920000
        cache.get_candles.assert_called_once_with("BTCUSDT", "1m", n=1)

    def test_returns_none_when_no_candles(self, mock_deps):
        clock, bus, cache, redis = mock_deps
        cache.get_candles.return_value = []

        engine = DataEngine(
            clock=clock, bus=bus, cache=cache,
            node_id="binance_live", redis_client=redis,
        )
        ts = engine.get_latest_candle_ts("BTCUSDT", "1m")
        assert ts is None


class TestRedisGracefulDegradation:
    """Test DataEngine works when Redis is unavailable."""

    def test_no_redis_client_no_crash(self, mock_deps):
        clock, bus, cache, _ = mock_deps
        engine = DataEngine(
            clock=clock, bus=bus, cache=cache,
            node_id="binance_live", redis_client=None,
        )
        candle = _make_candle()
        engine.on_raw_candle(candle)

        # L1 cache and bus still work
        cache.add_candle.assert_called_once()
        bus.publish.assert_called_once()

    def test_redis_connection_error_does_not_block(self, mock_deps):
        clock, bus, cache, redis = mock_deps
        redis.hset.side_effect = ConnectionError("Redis down")

        engine = DataEngine(
            clock=clock, bus=bus, cache=cache,
            node_id="binance_live", redis_client=redis,
        )
        candle = _make_candle()
        engine.on_raw_candle(candle)

        # L1 cache and bus still work despite Redis failure
        cache.add_candle.assert_called_once()
        bus.publish.assert_called_once()

    def test_redis_generic_exception_does_not_block(self, mock_deps):
        clock, bus, cache, redis = mock_deps
        redis.hset.side_effect = Exception("unexpected error")

        engine = DataEngine(
            clock=clock, bus=bus, cache=cache,
            node_id="binance_live", redis_client=redis,
        )
        engine.on_raw_candle(_make_candle())
        cache.add_candle.assert_called_once()


class TestUnclosedCandleIgnored:
    """Test that is_closed=False candles are ignored entirely."""

    def test_unclosed_candle_not_stored_or_published(self, mock_deps):
        clock, bus, cache, redis = mock_deps
        engine = DataEngine(
            clock=clock, bus=bus, cache=cache,
            node_id="binance_live", redis_client=redis,
        )
        candle = _make_candle(is_closed=False)
        engine.on_raw_candle(candle)

        cache.add_candle.assert_not_called()
        redis.hset.assert_not_called()
        bus.publish.assert_not_called()


class TestAggregationRedisSync:
    """Test that aggregated candles also sync to Redis."""

    def test_5m_aggregation_triggers_redis_sync(self, mock_deps):
        clock, bus, cache, redis = mock_deps
        engine = DataEngine(
            clock=clock, bus=bus, cache=cache,
            node_id="binance_live", redis_client=redis,
        )

        # Send 5 x 1m candles aligned to a 5m boundary
        base_ts = 1740481800000  # aligned to 5m boundary
        for i in range(5):
            candle = _make_candle(
                ts_open=base_ts + i * 60_000,
                ts_close=base_ts + (i + 1) * 60_000,
            )
            engine.on_raw_candle(candle)

        # 5 x 1m hset + at least 1 x 5m aggregated hset
        assert redis.hset.call_count >= 6

        # Verify a 5m key was written
        all_keys = [call[0][0] for call in redis.hset.call_args_list]
        assert any("candle:BTCUSDT:5m" in k for k in all_keys)
