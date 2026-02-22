"""Integration tests: BacktestEngine end-to-end with synthetic data.

Uses a mock data source to avoid requiring parquet files.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

import pytest

from ztrade.backtest.engine import BacktestConfig, BacktestEngine
from ztrade.core.events.market import CandleEvent
from ztrade.infra.clock import SimulatedClock
from ztrade.signal.strategies.ma_cross import MACrossStrategy


# ── Helpers ───────────────────────────────────────────────────────────────

def _make_candles(n: int = 100, base_price: float = 40000.0) -> list[CandleEvent]:
    """Generate n synthetic 1-minute BTCUSDT candles with a slow uptrend."""
    candles = []
    ts = 1_700_000_000_000  # milliseconds
    price = base_price
    for i in range(n):
        # Simple sawtooth to force MA crossovers
        if i % 20 < 10:
            price *= 1.001  # uptrend
        else:
            price *= 0.999  # downtrend
        p = Decimal(str(round(price, 2)))
        candles.append(CandleEvent(
            instrument_id="BTCUSDT",
            interval="1m",
            open=p,
            high=p * Decimal("1.0005"),
            low=p * Decimal("0.9995"),
            close=p,
            volume=Decimal("5.0"),
            ts_open=ts,
            ts_close=ts + 59_999,
            is_closed=True,
        ))
        ts += 60_000
    return candles


def _run_backtest(candles: list[CandleEvent]) -> "BacktestResult":
    """Run BacktestEngine with a mock data source returning `candles`."""
    clock = SimulatedClock()
    strategy = MACrossStrategy(
        clock=clock,
        instrument_id="BTCUSDT",
        fast_period=5,
        slow_period=10,
    )
    cfg = BacktestConfig(
        instrument_id="BTCUSDT",
        interval="1m",
        start_ms=candles[0].ts_open,
        end_ms=candles[-1].ts_close,
        initial_balance=Decimal("10000"),
        exchange="test",
        data_root="/tmp/ztrade_test_data",
    )
    engine = BacktestEngine(config=cfg, strategy=strategy)

    with patch.object(engine._source, "get_candles", return_value=candles):
        result = engine.run()

    return result


# ── Tests ─────────────────────────────────────────────────────────────────

class TestBacktestE2E:
    def test_backtest_produces_result_object(self):
        """BacktestEngine.run() returns a BacktestResult."""
        from ztrade.backtest.engine import BacktestResult
        candles = _make_candles(100)
        result = _run_backtest(candles)
        assert isinstance(result, BacktestResult)

    def test_backtest_equity_curve_has_entries(self):
        """equity_curve is populated with at least one entry."""
        candles = _make_candles(100)
        result = _run_backtest(candles)
        assert len(result.equity_curve) >= 1

    def test_backtest_initial_equity_correct(self):
        """initial_equity matches the configured initial_balance."""
        candles = _make_candles(50)
        result = _run_backtest(candles)
        assert result.initial_equity == Decimal("10000")

    def test_backtest_metrics_are_finite(self):
        """Key metrics are finite numbers (not NaN or inf)."""
        import math
        candles = _make_candles(100)
        result = _run_backtest(candles)
        # These may be 0.0 but must not be NaN/inf
        assert math.isfinite(float(result.total_return_pct))
        assert math.isfinite(float(result.max_drawdown_pct))

    def test_backtest_zero_candles_returns_empty_result(self):
        """When data source returns no candles, result has no trades."""
        clock = SimulatedClock()
        strategy = MACrossStrategy(
            clock=clock, instrument_id="BTCUSDT", fast_period=5, slow_period=10
        )
        cfg = BacktestConfig(
            instrument_id="BTCUSDT",
            interval="1m",
            start_ms=1_700_000_000_000,
            end_ms=1_700_001_000_000,
            initial_balance=Decimal("10000"),
            exchange="test",
            data_root="/tmp",
        )
        engine = BacktestEngine(config=cfg, strategy=strategy)
        with patch.object(engine._source, "get_candles", return_value=[]):
            result = engine.run()
        assert result.num_trades == 0
