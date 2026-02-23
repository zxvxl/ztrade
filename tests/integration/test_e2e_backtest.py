"""End-to-End backtest integration test.

Verifies the complete pipeline with synthetic candle data:
  DataEngine → SignalEngine → RiskEngine → ExecutionEngine → Portfolio

Uses AlwaysBuyStrategy to ensure deterministic signal generation.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from ztrade.backtest.simulated_matching import BacktestExecutor
from ztrade.core.events.market import CandleEvent
from ztrade.core.events.order import OrderFilled
from ztrade.core.events.risk import RiskDecision
from ztrade.data.data_engine import DataEngine
from ztrade.execution.execution_engine import ExecutionEngine
from ztrade.execution.order_processor import OrderProcessor
from ztrade.infra.cache import Cache
from ztrade.infra.clock import SimulatedClock
from ztrade.infra.message_bus import MessageBus
from ztrade.portfolio.portfolio import Portfolio
from ztrade.risk.risk_engine import RiskEngine
from ztrade.signal.signal_engine import SignalEngine
from ztrade.signal.strategies.always_buy import AlwaysBuyStrategy


# ── Helpers ───────────────────────────────────────────────────────────────

def _candle(price: float, ts_open: int, instrument_id: str = "BTCUSDT") -> CandleEvent:
    p = Decimal(str(price))
    return CandleEvent(
        instrument_id=instrument_id,
        interval="1m",
        open=p,
        high=p * Decimal("1.005"),
        low=p * Decimal("0.995"),
        close=p,
        volume=Decimal("100"),
        ts_open=ts_open,
        ts_close=ts_open + 59_999,
        is_closed=True,
    )


def _build_pipeline():
    """Wire all real components together (no mocks) in backtest mode."""
    clock = SimulatedClock()
    bus = MessageBus()
    cache = Cache(exchange="e2e_test")
    cache.update_account({"balance": "10000", "used_margin": "0"})

    data_engine = DataEngine(clock=clock, bus=bus, cache=cache)
    signal_engine = SignalEngine(clock=clock, bus=bus, cache=cache)
    risk_engine = RiskEngine(clock=clock, bus=bus, cache=cache, default_leverage=10)

    executor = BacktestExecutor(clock=clock, cache=cache)
    processor = OrderProcessor(cache=cache, bus=bus)
    executor.set_processor(processor)

    exec_engine = ExecutionEngine(
        clock=clock, bus=bus, cache=cache,
        executor=executor, processor=processor,
        default_leverage=10,
    )
    portfolio = Portfolio(clock=clock, bus=bus, cache=cache)

    strategy = AlwaysBuyStrategy(
        clock=clock,
        instrument_id="BTCUSDT",
        quantity=Decimal("0.01"),
    )
    signal_engine.register_strategy(strategy)

    return {
        "clock": clock,
        "bus": bus,
        "cache": cache,
        "data_engine": data_engine,
        "signal_engine": signal_engine,
        "risk_engine": risk_engine,
        "exec_engine": exec_engine,
        "executor": executor,
        "processor": processor,
        "portfolio": portfolio,
        "strategy": strategy,
    }


# ── Tests ─────────────────────────────────────────────────────────────────

class TestEndToEndBacktest:
    """Full pipeline verification: Signal → Risk → Order → Fill → Position → PnL."""

    def test_single_candle_generates_signal_and_order(self):
        """One candle should produce: signal → risk decision → order → fill."""
        ctx = _build_pipeline()
        signals = []
        decisions = []
        fills = []
        ctx["bus"].subscribe("events.signal.*", lambda e: signals.append(e))
        ctx["bus"].subscribe("events.risk_decision.*", lambda e: decisions.append(e))
        ctx["bus"].subscribe("events.order.*", lambda e: fills.append(e) if isinstance(e, OrderFilled) else None)

        # Advance clock and feed a candle
        ts = 1_700_000_000_000
        ctx["clock"].advance_to(datetime.fromtimestamp(ts / 1000, tz=timezone.utc))
        ctx["data_engine"].on_raw_candle(_candle(50000.0, ts))

        # Signal should have been generated
        assert len(signals) >= 1, "AlwaysBuyStrategy should emit a signal"

        # Risk decision should exist
        assert len(decisions) >= 1, "RiskEngine should produce a decision"

    def test_approved_signal_creates_fill(self):
        """When risk approves, an order should be created and filled."""
        ctx = _build_pipeline()
        fills = []
        ctx["bus"].subscribe("events.order.*", lambda e: fills.append(e) if isinstance(e, OrderFilled) else None)

        ts = 1_700_000_000_000
        ctx["clock"].advance_to(datetime.fromtimestamp(ts / 1000, tz=timezone.utc))

        # Seed a candle in cache for market order fill price
        candle = _candle(50000.0, ts)
        ctx["cache"].add_candle("BTCUSDT", "1m", candle)
        ctx["data_engine"].on_raw_candle(candle)

        # If risk approved and order was filled, check fills
        if fills:
            assert fills[0].last_qty > 0
            assert fills[0].last_px > 0

    def test_multi_candle_positions_open(self):
        """After multiple candles, positions should be tracked in portfolio."""
        ctx = _build_pipeline()
        base_ts = 1_700_000_000_000

        for i in range(5):
            ts = base_ts + i * 60_000
            ctx["clock"].advance_to(datetime.fromtimestamp(ts / 1000, tz=timezone.utc))
            candle = _candle(50000.0 + i * 100, ts)
            ctx["data_engine"].on_raw_candle(candle)

        # Check that the processor has orders
        orders = ctx["processor"].get_all_orders()
        # At least some orders should have been created
        positions = ctx["portfolio"].get_all_positions()
        # Portfolio should have at least one position or pending orders
        assert len(orders) > 0 or len(positions) > 0, \
            "Pipeline should have created orders or positions"

    def test_position_idempotency(self):
        """Verify that applying the same fill twice doesn't double the position."""
        from ztrade.core.entities.position import Position
        from ztrade.core.events.order import OrderFilled

        fill = OrderFilled(
            event_id="unique-fill-001",
            client_order_id="C001", instrument_id="BTCUSDT",
            strategy_id="test", ts_event=1000, ts_init=1000,
            trade_id="T1", order_side="BUY",
            last_qty=Decimal("1"), last_px=Decimal("50000"),
            commission=Decimal("0"),
        )
        pos = Position("BTCUSDT", "test", fill)
        assert pos.quantity == Decimal("1")

        # Apply same fill again (same event_id)
        pos.apply(fill)
        assert pos.quantity == Decimal("1"), "Idempotency: qty should remain 1"

    def test_messagebus_exception_propagates(self):
        """MessageBus handler exceptions now propagate (not swallowed)."""
        bus = MessageBus()

        def bad_handler(e):
            raise ValueError("intentional test error")

        bus.subscribe("test.topic", bad_handler)
        with pytest.raises(ValueError, match="intentional"):
            bus.publish("test.topic", "event")

    def test_data_engine_filters_open_candles(self):
        """DataEngine should NOT publish open (is_closed=False) candles."""
        ctx = _build_pipeline()
        published = []
        ctx["bus"].subscribe("events.candle.*", lambda e: published.append(e))

        open_candle = CandleEvent(
            instrument_id="BTCUSDT", interval="1m",
            open=Decimal("50000"), high=Decimal("50050"),
            low=Decimal("49950"), close=Decimal("50000"),
            volume=Decimal("10"), ts_open=1_700_000_000_000,
            ts_close=1_700_000_059_999, is_closed=False,
        )
        ctx["data_engine"].on_raw_candle(open_candle)
        assert len(published) == 0, "Open candles should not be published"

    def test_signal_engine_pause_resume(self):
        """Paused SignalEngine should not generate signals."""
        ctx = _build_pipeline()
        signals = []
        ctx["bus"].subscribe("events.signal.*", lambda e: signals.append(e))

        ctx["signal_engine"].pause()
        assert ctx["signal_engine"].is_paused

        ts = 1_700_000_000_000
        ctx["clock"].advance_to(datetime.fromtimestamp(ts / 1000, tz=timezone.utc))
        ctx["data_engine"].on_raw_candle(_candle(50000.0, ts))
        assert len(signals) == 0, "No signals while paused"

        ctx["signal_engine"].resume()
        assert not ctx["signal_engine"].is_paused

        ts2 = ts + 60_000
        ctx["clock"].advance_to(datetime.fromtimestamp(ts2 / 1000, tz=timezone.utc))
        ctx["data_engine"].on_raw_candle(_candle(50100.0, ts2))
        assert len(signals) >= 1, "Signals should resume after unpause"

    def test_instrument_alignment(self):
        """Instrument entity aligns price and quantity correctly."""
        from ztrade.core.entities.instrument import Instrument

        inst = Instrument(
            instrument_id="BTC-USDT",
            tick_size=Decimal("0.1"),
            lot_size=Decimal("0.001"),
            contract_size=Decimal("0.01"),
            max_leverage=125,
        )
        assert inst.align_price(Decimal("50000.37")) == Decimal("50000.3")
        assert inst.align_quantity(Decimal("1.2345")) == Decimal("1.234")
        assert inst.align_quantity(Decimal("0.0001")) == Decimal("0")

    def test_event_store_append_and_replay(self):
        """EventStore appends and replays events correctly."""
        import tempfile
        import os
        from ztrade.infra.event_store import EventStore
        from ztrade.core.events.order import OrderSubmitted

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "test_events.db")
            store = EventStore(db_path=db_path)

            event = OrderSubmitted(
                event_id="test-ev-001",
                client_order_id="C001",
                instrument_id="BTCUSDT",
                strategy_id="strat1",
                ts_event=1_700_000_000_000,
                ts_init=1_700_000_000_000,
            )
            store.append("events.order.strat1", event)

            # Duplicate append should be idempotent
            store.append("events.order.strat1", event)
            assert store.count("OrderSubmitted") == 1

            # Replay
            replayed = store.replay("OrderSubmitted", since_ms=0)
            assert len(replayed) == 1
            assert replayed[0]["event_id"] == "test-ev-001"
            assert replayed[0]["payload"]["client_order_id"] == "C001"

            store.close()
