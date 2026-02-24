"""Tests for ProtectionEngine — dual-layer stop loss protection.

Covers: register, update, order event tracking, local monitoring trigger,
retry/escalation, timeout, cleanup, and LONG/SHORT directions.
"""

from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest

from ztrade.core.events.market import CandleEvent
from ztrade.core.events.order import OrderAccepted, OrderFilled
from ztrade.core.events.position import PositionClosed, PositionOpened
from ztrade.core.events.system import AlertLevel
from ztrade.risk.protection_engine import (
    ProtectionEngine,
    StopStatus,
    _CONFIRMATION_TIMEOUT_S,
    _LONG_TRIGGER_TOLERANCE,
    _MAX_RETRIES,
    _SHORT_TRIGGER_TOLERANCE,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_engine():
    clock = MagicMock()
    clock.timestamp_ms.return_value = 1_000_000

    bus = MagicMock()
    cache = MagicMock()
    exec_engine = MagicMock()
    exec_engine.submit_stop_order.return_value = "STOP-abc123"

    engine = ProtectionEngine(
        clock=clock, bus=bus, cache=cache, execution_engine=exec_engine,
    )
    return engine, clock, bus, cache, exec_engine


def _candle(instrument_id: str, close: str, is_closed: bool = True) -> CandleEvent:
    return CandleEvent(
        instrument_id=instrument_id,
        interval="1m",
        open=Decimal(close),
        high=Decimal(close),
        low=Decimal(close),
        close=Decimal(close),
        volume=Decimal("100"),
        ts_open=0,
        ts_close=60000,
        is_closed=is_closed,
    )


# ---------------------------------------------------------------------------
# P0-1.1: register_protection
# ---------------------------------------------------------------------------

class TestRegisterProtection:
    def test_creates_record_and_submits_stop(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1",
            instrument_id="BTC-USDT",
            strategy_id="ma_cross",
            direction="LONG",
            quantity=Decimal("0.1"),
            stop_price=Decimal("50000"),
        )

        prot = engine.get_protection("pos-1")
        assert prot is not None
        assert prot.position_id == "pos-1"
        assert prot.stop_price == Decimal("50000")
        assert prot.direction == "LONG"
        assert prot.stop_status == StopStatus.PENDING
        exec.submit_stop_order.assert_called_once()

    def test_duplicate_register_ignored(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )
        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("49000"),
        )

        # Only one submit
        assert exec.submit_stop_order.call_count == 1
        # Price unchanged
        assert engine.get_protection("pos-1").stop_price == Decimal("50000")


# ---------------------------------------------------------------------------
# P0-1.2: update_stop_price
# ---------------------------------------------------------------------------

class TestUpdateStopPrice:
    def test_cancels_old_and_submits_new(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )

        exec.submit_stop_order.return_value = "STOP-new456"
        engine.update_stop_price("pos-1", Decimal("51000"))

        prot = engine.get_protection("pos-1")
        assert prot.stop_price == Decimal("51000")
        assert prot.stop_status == StopStatus.PENDING
        assert prot.retry_count == 0
        exec.cancel_order.assert_called_once_with("STOP-abc123")
        assert exec.submit_stop_order.call_count == 2

    def test_update_nonexistent_position_noop(self):
        engine, clock, bus, cache, exec = _make_engine()
        engine.update_stop_price("nonexistent", Decimal("50000"))
        exec.cancel_order.assert_not_called()


# ---------------------------------------------------------------------------
# P0-1.3 & P0-1.4: Order event tracking
# ---------------------------------------------------------------------------

class TestOrderEventTracking:
    def test_order_accepted_sets_active(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )

        accepted = OrderAccepted(
            event_id="e1", client_order_id="STOP-abc123",
            instrument_id="BTC-USDT", strategy_id="ma_cross",
            ts_event=1000, ts_init=1000, venue_order_id="exch-001",
        )
        engine._on_order_event(accepted)

        prot = engine.get_protection("pos-1")
        assert prot.stop_status == StopStatus.ACTIVE
        assert prot.exchange_confirmed is True

    def test_order_filled_sets_triggered(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )

        filled = OrderFilled(
            event_id="e2", client_order_id="STOP-abc123",
            instrument_id="BTC-USDT", strategy_id="ma_cross",
            ts_event=2000, ts_init=2000,
            order_side="SELL", last_qty=Decimal("0.1"),
            last_px=Decimal("49990"), commission=Decimal("2"),
        )
        engine._on_order_event(filled)

        prot = engine.get_protection("pos-1")
        assert prot.stop_status == StopStatus.TRIGGERED

    def test_unrelated_order_event_ignored(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )

        accepted = OrderAccepted(
            event_id="e1", client_order_id="OTHER-ORDER",
            instrument_id="BTC-USDT", strategy_id="ma_cross",
            ts_event=1000, ts_init=1000,
        )
        engine._on_order_event(accepted)

        prot = engine.get_protection("pos-1")
        assert prot.stop_status == StopStatus.PENDING


# ---------------------------------------------------------------------------
# P0-1.5 & P0-1.6: Local monitoring trigger
# ---------------------------------------------------------------------------

class TestLocalMonitoring:
    def test_long_trigger_when_price_breaches_stop(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )

        # Force local monitoring
        prot = engine.get_protection("pos-1")
        prot.local_monitoring = True

        # Price at stop level → should trigger
        candle = _candle("BTC-USDT", "50000")
        engine._on_candle(candle)

        # Should have submitted a MARKET close (second call after initial stop)
        assert exec.submit_stop_order.call_count == 2
        assert prot.stop_status == StopStatus.TRIGGERED

    def test_long_no_trigger_when_price_above_stop(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )

        prot = engine.get_protection("pos-1")
        prot.local_monitoring = True

        # Price well above stop
        candle = _candle("BTC-USDT", "55000")
        engine._on_candle(candle)

        # Only the initial registration call
        assert exec.submit_stop_order.call_count == 1

    def test_short_trigger_when_price_breaches_stop(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="SHORT",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )

        prot = engine.get_protection("pos-1")
        prot.local_monitoring = True

        # Price at stop level → should trigger (SHORT: price >= stop * 0.999)
        candle = _candle("BTC-USDT", "50000")
        engine._on_candle(candle)

        assert exec.submit_stop_order.call_count == 2
        assert prot.stop_status == StopStatus.TRIGGERED

    def test_short_no_trigger_when_price_below_stop(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="SHORT",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )

        prot = engine.get_protection("pos-1")
        prot.local_monitoring = True

        candle = _candle("BTC-USDT", "45000")
        engine._on_candle(candle)

        assert exec.submit_stop_order.call_count == 1

    def test_unclosed_candle_ignored(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )

        prot = engine.get_protection("pos-1")
        prot.local_monitoring = True

        candle = _candle("BTC-USDT", "49000", is_closed=False)
        engine._on_candle(candle)

        # Should NOT trigger (candle not closed)
        assert exec.submit_stop_order.call_count == 1

    def test_triggered_protection_skipped(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )

        prot = engine.get_protection("pos-1")
        prot.stop_status = StopStatus.TRIGGERED
        prot.local_monitoring = True

        candle = _candle("BTC-USDT", "40000")
        engine._on_candle(candle)

        # No new submission for already-triggered protection
        assert exec.submit_stop_order.call_count == 1


# ---------------------------------------------------------------------------
# P0-1.7: Retry and escalation
# ---------------------------------------------------------------------------

class TestRetryAndEscalation:
    def test_escalate_after_max_retries(self):
        engine, clock, bus, cache, exec = _make_engine()

        # Make submit_stop_order fail
        exec.submit_stop_order.side_effect = RuntimeError("network error")

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )

        prot = engine.get_protection("pos-1")
        assert prot.retry_count == 1  # First attempt failed

        # 2nd and 3rd retries
        engine._submit_stop(prot)
        assert prot.retry_count == 2

        engine._submit_stop(prot)
        assert prot.retry_count == 3
        assert prot.stop_status == StopStatus.FAILED
        assert prot.local_monitoring is True

        # AlertEvent published
        alert_calls = [c for c in bus.publish.call_args_list if c[0][0] == "events.alert"]
        assert len(alert_calls) >= 1
        alert = alert_calls[-1][0][1]
        assert alert.level == AlertLevel.CRITICAL

    def test_successful_submit_no_escalation(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )

        prot = engine.get_protection("pos-1")
        assert prot.retry_count == 0
        assert prot.stop_status == StopStatus.PENDING
        assert prot.local_monitoring is False


# ---------------------------------------------------------------------------
# P0-1.8: Confirmation timeout
# ---------------------------------------------------------------------------

class TestConfirmationTimeout:
    def test_timeout_triggers_escalation(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )

        # Advance clock past timeout
        clock.timestamp_ms.return_value = 1_000_000 + (_CONFIRMATION_TIMEOUT_S + 1) * 1000

        candle = _candle("BTC-USDT", "55000")  # Price safe — no local trigger
        engine._on_candle(candle)

        prot = engine.get_protection("pos-1")
        assert prot.stop_status == StopStatus.FAILED
        assert prot.local_monitoring is True

    def test_no_timeout_within_window(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )

        # Still within timeout window
        clock.timestamp_ms.return_value = 1_000_000 + 10_000

        candle = _candle("BTC-USDT", "55000")
        engine._on_candle(candle)

        prot = engine.get_protection("pos-1")
        assert prot.stop_status == StopStatus.PENDING

    def test_confirmed_stop_no_timeout(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )

        # Confirm the stop
        accepted = OrderAccepted(
            event_id="e1", client_order_id="STOP-abc123",
            instrument_id="BTC-USDT", strategy_id="ma_cross",
            ts_event=1000, ts_init=1000,
        )
        engine._on_order_event(accepted)

        # Advance clock way past timeout
        clock.timestamp_ms.return_value = 1_000_000 + 999_999

        candle = _candle("BTC-USDT", "55000")
        engine._on_candle(candle)

        prot = engine.get_protection("pos-1")
        assert prot.stop_status == StopStatus.ACTIVE  # Still active, no escalation


# ---------------------------------------------------------------------------
# P0-1.9: Cleanup on position close
# ---------------------------------------------------------------------------

class TestCleanup:
    def test_position_closed_removes_protection(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )
        assert engine.get_protection("pos-1") is not None

        closed = PositionClosed(
            event_id="e1", position_id="pos-1",
            instrument_id="BTC-USDT", strategy_id="ma_cross",
            ts_event=2000, ts_init=2000,
            realized_pnl=Decimal("-100"),
        )
        engine._on_position_event(closed)

        assert engine.get_protection("pos-1") is None

    def test_cleanup_cancels_pending_stop(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )

        # Mark as ACTIVE (exchange confirmed)
        prot = engine.get_protection("pos-1")
        prot.stop_status = StopStatus.ACTIVE

        closed = PositionClosed(
            event_id="e1", position_id="pos-1",
            instrument_id="BTC-USDT", strategy_id="ma_cross",
            ts_event=2000, ts_init=2000,
        )
        engine._on_position_event(closed)

        exec.cancel_order.assert_called_once_with("STOP-abc123")

    def test_cleanup_already_triggered_no_cancel(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )

        prot = engine.get_protection("pos-1")
        prot.stop_status = StopStatus.TRIGGERED

        closed = PositionClosed(
            event_id="e1", position_id="pos-1",
            instrument_id="BTC-USDT", strategy_id="ma_cross",
            ts_event=2000, ts_init=2000,
        )
        engine._on_position_event(closed)

        exec.cancel_order.assert_not_called()


# ---------------------------------------------------------------------------
# P0-1.10: Unprotected position warning
# ---------------------------------------------------------------------------

class TestUnprotectedPositionWarning:
    def test_position_opened_without_protection_warns(self):
        engine, clock, bus, cache, exec = _make_engine()

        opened = PositionOpened(
            event_id="e1", position_id="pos-1",
            instrument_id="BTC-USDT", strategy_id="ma_cross",
            ts_event=1000, ts_init=1000,
            side="LONG", quantity=Decimal("0.1"),
            avg_entry_price=Decimal("50000"),
        )

        with patch("ztrade.risk.protection_engine.logger") as mock_logger:
            engine._on_position_event(opened)
            mock_logger.warning.assert_called_once()
            assert "UNPROTECTED" in mock_logger.warning.call_args[0][0]

    def test_position_opened_with_protection_no_warning(self):
        engine, clock, bus, cache, exec = _make_engine()

        engine.register_protection(
            position_id="pos-1", instrument_id="BTC-USDT",
            strategy_id="ma_cross", direction="LONG",
            quantity=Decimal("0.1"), stop_price=Decimal("50000"),
        )

        opened = PositionOpened(
            event_id="e1", position_id="pos-1",
            instrument_id="BTC-USDT", strategy_id="ma_cross",
            ts_event=1000, ts_init=1000,
            side="LONG", quantity=Decimal("0.1"),
            avg_entry_price=Decimal("50000"),
        )

        with patch("ztrade.risk.protection_engine.logger") as mock_logger:
            engine._on_position_event(opened)
            mock_logger.warning.assert_not_called()
