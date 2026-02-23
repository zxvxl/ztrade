"""Unit tests for Order and Position entities (event sourcing state machines).

Ref: ADR-018 §5, §6, §12
"""

from decimal import Decimal

import pytest

from ztrade.core.entities.order import Order, OrderStatus
from ztrade.core.entities.position import Position, PositionSide
from ztrade.core.events.order import (
    OrderAccepted,
    OrderCanceled,
    OrderDenied,
    OrderFilled,
    OrderInitialized,
    OrderRejected,
    OrderSubmitted,
)
from ztrade.core.exceptions import InvalidStateTransition


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _init_event(
    client_order_id: str = "C001",
    instrument_id: str = "BTCUSDT",
    strategy_id: str = "strat1",
    side: str = "BUY",
    order_type: str = "LIMIT",
    quantity: Decimal = Decimal("1"),
    price: Decimal | None = Decimal("50000"),
) -> OrderInitialized:
    return OrderInitialized(
        event_id="e1",
        client_order_id=client_order_id,
        instrument_id=instrument_id,
        strategy_id=strategy_id,
        ts_event=1_000,
        ts_init=1_000,
        order_type=order_type,
        side=side,
        quantity=quantity,
        price=price,
    )


_fill_counter = 0

def _fill_event(
    client_order_id: str = "C001",
    last_qty: Decimal = Decimal("1"),
    last_px: Decimal = Decimal("50000"),
    order_side: str = "BUY",
    commission: Decimal = Decimal("0"),
) -> OrderFilled:
    global _fill_counter
    _fill_counter += 1
    return OrderFilled(
        event_id=f"e_fill_{_fill_counter}",
        client_order_id=client_order_id,
        instrument_id="BTCUSDT",
        strategy_id="strat1",
        ts_event=2_000,
        ts_init=2_000,
        trade_id=f"T{_fill_counter}",
        order_side=order_side,
        last_qty=last_qty,
        last_px=last_px,
        commission=commission,
    )


# ---------------------------------------------------------------------------
# Order state machine tests
# ---------------------------------------------------------------------------

class TestOrderStateMachine:

    def test_initial_status(self):
        order = Order(_init_event())
        assert order.status == OrderStatus.INITIALIZED

    def test_initialized_to_denied(self):
        order = Order(_init_event())
        order.apply(OrderDenied(
            event_id="e2", client_order_id="C001",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=2_000, ts_init=2_000, reason="insufficient margin"
        ))
        assert order.status == OrderStatus.DENIED
        assert order.is_closed

    def test_full_lifecycle_limit_order(self):
        order = Order(_init_event("C002"))
        order.apply(OrderSubmitted(
            event_id="e2", client_order_id="C002",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=1_001, ts_init=1_001,
        ))
        assert order.status == OrderStatus.SUBMITTED

        order.apply(OrderAccepted(
            event_id="e3", client_order_id="C002",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=1_002, ts_init=1_002, venue_order_id="V999",
        ))
        assert order.status == OrderStatus.ACCEPTED
        assert order.venue_order_id == "V999"

        order.apply(_fill_event("C002"))
        assert order.status == OrderStatus.FILLED
        assert order.avg_px == Decimal("50000")
        assert order.filled_qty == Decimal("1")
        assert order.leaves_qty == Decimal("0")
        assert order.is_closed

    def test_partial_fill_then_fill(self):
        order = Order(_init_event("C003", quantity=Decimal("2")))
        order.apply(OrderSubmitted(
            event_id="e2", client_order_id="C003",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=1_001, ts_init=1_001,
        ))
        order.apply(OrderAccepted(
            event_id="e3", client_order_id="C003",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=1_002, ts_init=1_002,
        ))
        # First partial fill
        order.apply(_fill_event("C003", last_qty=Decimal("1"), last_px=Decimal("50000")))
        assert order.status == OrderStatus.PARTIALLY_FILLED
        assert order.filled_qty == Decimal("1")
        assert order.leaves_qty == Decimal("1")

        # Second fill completes the order
        order.apply(_fill_event("C003", last_qty=Decimal("1"), last_px=Decimal("51000")))
        assert order.status == OrderStatus.FILLED
        assert order.filled_qty == Decimal("2")
        # avg_px = (50000 + 51000) / 2
        assert order.avg_px == Decimal("50500")

    def test_cancel_from_accepted(self):
        order = Order(_init_event("C004"))
        order.apply(OrderSubmitted(
            event_id="e2", client_order_id="C004",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=1_001, ts_init=1_001,
        ))
        order.apply(OrderAccepted(
            event_id="e3", client_order_id="C004",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=1_002, ts_init=1_002,
        ))
        order.apply(OrderCanceled(
            event_id="e4", client_order_id="C004",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=1_003, ts_init=1_003,
        ))
        assert order.status == OrderStatus.CANCELED
        assert order.is_closed

    def test_rejected_from_submitted(self):
        order = Order(_init_event("C005"))
        order.apply(OrderSubmitted(
            event_id="e2", client_order_id="C005",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=1_001, ts_init=1_001,
        ))
        order.apply(OrderRejected(
            event_id="e3", client_order_id="C005",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=1_002, ts_init=1_002, reason="price out of band",
        ))
        assert order.status == OrderStatus.REJECTED
        assert order.is_closed

    def test_invalid_transition_raises(self):
        order = Order(_init_event("C006"))
        with pytest.raises(InvalidStateTransition):
            # Cannot fill a just-INITIALIZED order
            order.apply(_fill_event("C006"))

    def test_events_list_grows(self):
        order = Order(_init_event("C007"))
        assert len(order.events) == 1
        order.apply(OrderSubmitted(
            event_id="e2", client_order_id="C007",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=1_001, ts_init=1_001,
        ))
        assert len(order.events) == 2


# ---------------------------------------------------------------------------
# Position PnL tests
# ---------------------------------------------------------------------------

class TestPosition:

    def _buy_fill(self, qty: str = "1", px: str = "50000", commission: str = "0") -> OrderFilled:
        return _fill_event(
            last_qty=Decimal(qty),
            last_px=Decimal(px),
            order_side="BUY",
            commission=Decimal(commission),
        )

    def _sell_fill(self, qty: str = "1", px: str = "52000", commission: str = "0") -> OrderFilled:
        return _fill_event(
            last_qty=Decimal(qty),
            last_px=Decimal(px),
            order_side="SELL",
            commission=Decimal(commission),
        )

    def test_long_open(self):
        pos = Position("BTCUSDT", "strat1", self._buy_fill("1", "50000"))
        assert pos.side == PositionSide.LONG
        assert pos.quantity == Decimal("1")
        assert pos.avg_entry_price == Decimal("50000")

    def test_long_unrealized_pnl_profit(self):
        pos = Position("BTCUSDT", "strat1", self._buy_fill("1", "50000"))
        pnl = pos.calc_unrealized_pnl(Decimal("52000"))
        assert pnl == Decimal("2000")

    def test_long_unrealized_pnl_loss(self):
        pos = Position("BTCUSDT", "strat1", self._buy_fill("1", "50000"))
        pnl = pos.calc_unrealized_pnl(Decimal("48000"))
        assert pnl == Decimal("-2000")

    def test_short_open(self):
        pos = Position("BTCUSDT", "strat1", self._sell_fill("1", "50000"))
        assert pos.side == PositionSide.SHORT
        assert pos.quantity == Decimal("1")
        assert pos.avg_entry_price == Decimal("50000")

    def test_short_unrealized_pnl_profit(self):
        pos = Position("BTCUSDT", "strat1", self._sell_fill("1", "50000"))
        pnl = pos.calc_unrealized_pnl(Decimal("48000"))
        assert pnl == Decimal("2000")

    def test_long_close_realized_pnl(self):
        pos = Position("BTCUSDT", "strat1", self._buy_fill("1", "50000"))
        pos.apply(self._sell_fill("1", "52000"))
        assert pos.is_closed
        assert pos.realized_pnl == Decimal("2000")

    def test_long_partial_close(self):
        pos = Position("BTCUSDT", "strat1", self._buy_fill("2", "50000"))
        pos.apply(self._sell_fill("1", "52000"))
        assert not pos.is_closed
        assert pos.quantity == Decimal("1")
        assert pos.realized_pnl == Decimal("2000")

    def test_from_events_reconstructs_position(self):
        fills = [
            self._buy_fill("1", "50000"),
            self._buy_fill("1", "51000"),
        ]
        pos = Position.from_events("BTCUSDT", "strat1", fills)
        assert pos is not None
        assert pos.quantity == Decimal("2")
        # avg = (50000 + 51000) / 2 = 50500
        assert pos.avg_entry_price == Decimal("50500")

    def test_from_events_empty_returns_none(self):
        assert Position.from_events("BTCUSDT", "strat1", []) is None

    def test_commission_deducted_from_realized_pnl(self):
        pos = Position("BTCUSDT", "strat1", self._buy_fill("1", "50000"))
        pos.apply(self._sell_fill("1", "52000", commission="10"))
        # gross pnl = 2000, commission = 10, net = 1990
        assert pos.realized_pnl == Decimal("1990")
