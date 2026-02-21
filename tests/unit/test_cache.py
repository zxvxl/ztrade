"""Unit tests for the two-level Cache (L1 only, no Redis)."""

import time
from decimal import Decimal

import pytest

from ztrade.core.entities.candle import Interval
from ztrade.core.events.market import CandleEvent
from ztrade.infra.cache import Cache, MAX_CANDLE_BARS, ORDER_TERMINAL_TTL_S


def _make_candle(instrument_id: str = "BTCUSDT", interval: str = "1m") -> CandleEvent:
    return CandleEvent(
        instrument_id=instrument_id,
        interval=interval,
        open=Decimal("50000"),
        high=Decimal("51000"),
        low=Decimal("49000"),
        close=Decimal("50500"),
        volume=Decimal("100"),
        ts_open=1_000_000,
        ts_close=1_060_000,
        is_closed=True,
    )


class _FakeOrder:
    def __init__(self, client_order_id: str, status: str = "ACCEPTED"):
        self.client_order_id = client_order_id
        self.status = status


class TestCacheAccount:

    def test_get_account_empty(self):
        cache = Cache("binance")
        assert cache.get_account() == {}

    def test_update_and_get_account(self):
        cache = Cache("binance")
        cache.update_account({"balance": "1000", "currency": "USDT"})
        acc = cache.get_account()
        assert acc["balance"] == "1000"

    def test_update_account_merges(self):
        cache = Cache("binance")
        cache.update_account({"balance": "1000"})
        cache.update_account({"margin": "200"})
        acc = cache.get_account()
        assert acc["balance"] == "1000"
        assert acc["margin"] == "200"


class TestCachePositions:

    def test_add_and_get_position(self):
        cache = Cache("binance")
        cache.add_position("pos1", {"instrument": "BTCUSDT", "qty": "1"})
        p = cache.get_position("pos1")
        assert p is not None
        assert p["qty"] == "1"

    def test_get_nonexistent_position(self):
        cache = Cache("binance")
        assert cache.get_position("nonexistent") is None

    def test_get_all_positions(self):
        cache = Cache("binance")
        cache.add_position("pos1", {"qty": "1"})
        cache.add_position("pos2", {"qty": "2"})
        positions = cache.get_all_positions()
        assert len(positions) == 2

    def test_update_position(self):
        cache = Cache("binance")
        cache.add_position("pos1", {"qty": "1"})
        cache.update_position("pos1", {"qty": "2"})
        assert cache.get_position("pos1")["qty"] == "2"

    def test_remove_position(self):
        cache = Cache("binance")
        cache.add_position("pos1", {"qty": "1"})
        cache.remove_position("pos1")
        assert cache.get_position("pos1") is None


class TestCacheOrders:

    def test_add_and_get_order(self):
        cache = Cache("binance")
        order = _FakeOrder("C001")
        cache.add_order("C001", order)
        assert cache.get_order("C001") is order

    def test_get_nonexistent_order(self):
        cache = Cache("binance")
        assert cache.get_order("C999") is None

    def test_get_all_orders(self):
        cache = Cache("binance")
        cache.add_order("C001", _FakeOrder("C001"))
        cache.add_order("C002", _FakeOrder("C002"))
        orders = cache.get_all_orders()
        assert len(orders) == 2

    def test_update_order(self):
        cache = Cache("binance")
        cache.add_order("C001", _FakeOrder("C001", "ACCEPTED"))
        updated = _FakeOrder("C001", "FILLED")
        cache.update_order("C001", updated)
        assert cache.get_order("C001") is updated

    def test_terminal_order_expires_after_ttl(self):
        cache = Cache("binance")
        order = _FakeOrder("C001", "FILLED")
        cache.add_order("C001", order)
        # Manually set expiry to past
        import time as t
        cache._order_expiry["C001"] = t.monotonic() - 1  # already expired
        assert cache.get_order("C001") is None

    def test_non_terminal_order_does_not_expire(self):
        cache = Cache("binance")
        order = _FakeOrder("C001", "ACCEPTED")
        cache.add_order("C001", order)
        cache.update_order("C001", order)  # non-terminal status
        assert "C001" not in cache._order_expiry  # no expiry set


class TestCacheCandles:

    def test_add_and_get_candle(self):
        cache = Cache("binance")
        candle = _make_candle()
        cache.add_candle("BTCUSDT", "1m", candle)
        candles = cache.get_candles("BTCUSDT", "1m")
        assert len(candles) == 1
        assert candles[0] is candle

    def test_get_candles_empty(self):
        cache = Cache("binance")
        assert cache.get_candles("BTCUSDT", "1m") == []

    def test_get_candles_with_n(self):
        cache = Cache("binance")
        for _ in range(10):
            cache.add_candle("BTCUSDT", "1m", _make_candle())
        assert len(cache.get_candles("BTCUSDT", "1m", n=5)) == 5
        assert len(cache.get_candles("BTCUSDT", "1m")) == 10

    def test_max_candle_bars_enforced(self):
        cache = Cache("binance")
        for _ in range(MAX_CANDLE_BARS + 50):
            cache.add_candle("BTCUSDT", "1m", _make_candle())
        assert len(cache.get_candles("BTCUSDT", "1m")) == MAX_CANDLE_BARS

    def test_add_candles_batch(self):
        cache = Cache("binance")
        candles = [_make_candle() for _ in range(5)]
        cache.add_candles("BTCUSDT", "1m", candles)
        assert len(cache.get_candles("BTCUSDT", "1m")) == 5

    def test_different_intervals_isolated(self):
        cache = Cache("binance")
        cache.add_candle("BTCUSDT", "1m", _make_candle("BTCUSDT", "1m"))
        cache.add_candle("BTCUSDT", "5m", _make_candle("BTCUSDT", "5m"))
        assert len(cache.get_candles("BTCUSDT", "1m")) == 1
        assert len(cache.get_candles("BTCUSDT", "5m")) == 1


class TestCacheDailyPnL:

    def test_default_pnl_is_zero(self):
        cache = Cache("binance")
        assert cache.get_symbol_daily_pnl("BTCUSDT") == Decimal(0)

    def test_update_and_get(self):
        cache = Cache("binance")
        cache.update_symbol_daily_pnl("BTCUSDT", Decimal("150.75"))
        assert cache.get_symbol_daily_pnl("BTCUSDT") == Decimal("150.75")

    def test_reset_clears_all(self):
        cache = Cache("binance")
        cache.update_symbol_daily_pnl("BTCUSDT", Decimal("100"))
        cache.update_symbol_daily_pnl("ETHUSDT", Decimal("50"))
        cache.reset_daily_pnl()
        assert cache.get_symbol_daily_pnl("BTCUSDT") == Decimal(0)
        assert cache.get_symbol_daily_pnl("ETHUSDT") == Decimal(0)
