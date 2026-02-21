"""Unit tests for OrderProcessor (event sourcing idempotency and state machine)."""

from decimal import Decimal

import pytest

from ztrade.core.entities.order import Order, OrderStatus
from ztrade.core.events.order import (
    OrderAccepted, OrderFilled, OrderInitialized, OrderSubmitted,
)
from ztrade.core.exceptions import InvalidStateTransition
from ztrade.execution.order_processor import OrderProcessor
from ztrade.infra.cache import Cache
from ztrade.infra.message_bus import BacktestMessageBus


def _make_init(coid: str = "C001") -> OrderInitialized:
    return OrderInitialized(
        event_id=f"init-{coid}",
        client_order_id=coid,
        instrument_id="BTCUSDT",
        strategy_id="strat1",
        ts_event=1000,
        ts_init=1000,
        order_type="LIMIT",
        side="BUY",
        quantity=Decimal("1"),
        price=Decimal("50000"),
    )


def _processor() -> tuple[OrderProcessor, BacktestMessageBus, list]:
    bus = BacktestMessageBus()
    cache = Cache("binance")
    events = []
    bus.subscribe("events.order.strat1", lambda e: events.append(e))
    proc = OrderProcessor(cache=cache, bus=bus)
    return proc, bus, events


class TestOrderProcessor:

    def test_process_init_creates_order(self):
        proc, _, _ = _processor()
        order = proc.process(_make_init("C001"))
        assert order is not None
        assert order.status == OrderStatus.INITIALIZED
        assert proc.get_order("C001") is order

    def test_process_publishes_event_on_bus(self):
        proc, _, events = _processor()
        proc.process(_make_init("C001"))
        assert len(events) == 1
        assert isinstance(events[0], OrderInitialized)

    def test_process_full_lifecycle(self):
        proc, _, events = _processor()
        proc.process(_make_init("C002"))
        proc.process(OrderSubmitted(
            event_id="s1", client_order_id="C002",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=1001, ts_init=1001,
        ))
        proc.process(OrderAccepted(
            event_id="a1", client_order_id="C002",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=1002, ts_init=1002, venue_order_id="V123",
        ))
        proc.process(OrderFilled(
            event_id="f1", client_order_id="C002",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=1003, ts_init=1003,
            trade_id="T1", order_side="BUY",
            last_qty=Decimal("1"), last_px=Decimal("50000"),
            commission=Decimal("0"),
        ))
        order = proc.get_order("C002")
        assert order.status == OrderStatus.FILLED
        assert len(events) == 4

    def test_idempotency_duplicate_event(self):
        proc, _, events = _processor()
        init = _make_init("C003")
        proc.process(init)
        proc.process(init)  # duplicate event_id
        assert len(events) == 1  # second call ignored

    def test_unknown_order_raises(self):
        proc, _, _ = _processor()
        with pytest.raises(ValueError, match="C999"):
            proc.process(OrderSubmitted(
                event_id="s1", client_order_id="C999",
                instrument_id="BTCUSDT", strategy_id="strat1",
                ts_event=1001, ts_init=1001,
            ))

    def test_invalid_transition_propagates(self):
        proc, _, _ = _processor()
        proc.process(_make_init("C004"))
        with pytest.raises(InvalidStateTransition):
            proc.process(OrderFilled(
                event_id="f1", client_order_id="C004",
                instrument_id="BTCUSDT", strategy_id="strat1",
                ts_event=1001, ts_init=1001,
                trade_id="T1", order_side="BUY",
                last_qty=Decimal("1"), last_px=Decimal("50000"),
                commission=Decimal("0"),
            ))

    def test_order_synced_to_cache(self):
        bus = BacktestMessageBus()
        cache = Cache("binance")
        proc = OrderProcessor(cache=cache, bus=bus)
        proc.process(_make_init("C005"))
        assert cache.get_order("C005") is not None

    def test_get_all_orders(self):
        proc, _, _ = _processor()
        proc.process(_make_init("C006"))
        proc.process(_make_init("C007"))
        assert len(proc.get_all_orders()) == 2


class TestPortfolioIntegration:
    """Smoke-test Portfolio receives fills and maintains positions."""

    def test_portfolio_opens_position_on_fill(self):
        from datetime import datetime, timezone
        from ztrade.infra.clock import SimulatedClock
        from ztrade.portfolio.portfolio import Portfolio

        clock = SimulatedClock(start_time=datetime(2024, 1, 1, tzinfo=timezone.utc))
        bus = BacktestMessageBus()
        cache = Cache("binance")
        cache.update_account({"balance": "10000", "used_margin": "0"})

        portfolio = Portfolio(clock=clock, bus=bus, cache=cache)
        position_events = []
        bus.subscribe("events.position.strat1", lambda e: position_events.append(e))

        fill = OrderFilled(
            event_id="f1", client_order_id="C001",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=1000, ts_init=1000,
            trade_id="T1", order_side="BUY",
            last_qty=Decimal("1"), last_px=Decimal("50000"),
            commission=Decimal("0"),
        )
        bus.publish("events.order.strat1", fill)

        pos = portfolio.get_position("strat1", "BTCUSDT")
        assert pos is not None
        assert pos.quantity == Decimal("1")
        assert pos.avg_entry_price == Decimal("50000")

        from ztrade.core.events.position import PositionOpened
        assert len(position_events) == 1
        assert isinstance(position_events[0], PositionOpened)

    def test_portfolio_closes_position_on_full_fill(self):
        from datetime import datetime, timezone
        from ztrade.infra.clock import SimulatedClock
        from ztrade.portfolio.portfolio import Portfolio
        from ztrade.core.events.position import PositionClosed

        clock = SimulatedClock(start_time=datetime(2024, 1, 1, tzinfo=timezone.utc))
        bus = BacktestMessageBus()
        cache = Cache("binance")
        portfolio = Portfolio(clock=clock, bus=bus, cache=cache)

        position_events = []
        bus.subscribe("events.position.strat1", lambda e: position_events.append(e))

        # Open position
        bus.publish("events.order.strat1", OrderFilled(
            event_id="f1", client_order_id="C001",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=1000, ts_init=1000,
            trade_id="T1", order_side="BUY",
            last_qty=Decimal("1"), last_px=Decimal("50000"),
            commission=Decimal("0"),
        ))
        # Close position
        bus.publish("events.order.strat1", OrderFilled(
            event_id="f2", client_order_id="C002",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=2000, ts_init=2000,
            trade_id="T2", order_side="SELL",
            last_qty=Decimal("1"), last_px=Decimal("52000"),
            commission=Decimal("0"),
        ))

        pos = portfolio.get_position("strat1", "BTCUSDT")
        assert pos is None  # removed from active positions

        closed_event = next(e for e in position_events if isinstance(e, PositionClosed))
        assert closed_event.realized_pnl == Decimal("2000")
