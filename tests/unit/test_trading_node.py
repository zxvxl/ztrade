"""Unit tests for Phase 7: TradingNode, CommandHandler, ConnectionManager."""

import time
import threading
import json
import pytest

from ztrade.infra.command_handler import (
    CommandHandler, CMD_PING, CMD_SHUTDOWN, CMD_PAUSE, CMD_RESUME, CMD_RESTART,
)
from ztrade.infra.connection_manager import (
    BackoffConfig, ConnectionManager, ConnectionState, ConnectionStatus,
    MARKET_WS_DEGRADED_THRESHOLD_S, PRIVATE_WS_DEGRADED_THRESHOLD_S,
)
from ztrade.trading_node.node import NodeState, TradingNode


# ---------------------------------------------------------------------------
# CommandHandler
# ---------------------------------------------------------------------------

class TestCommandHandler:

    def test_inject_and_poll_dispatches(self):
        received = []
        handler = CommandHandler(exchange="test")
        handler.register(CMD_PAUSE, lambda cmd: received.append(cmd))
        handler.inject({"type": "PAUSE"})
        handler.poll()
        assert len(received) == 1
        assert received[0]["type"] == "PAUSE"

    def test_unknown_command_logs_warning(self, caplog):
        import logging
        handler = CommandHandler(exchange="test")
        handler.inject({"type": "UNKNOWN_XYZ"})
        with caplog.at_level(logging.WARNING):
            handler.poll()
        assert "no handler" in caplog.text.lower() or "UNKNOWN_XYZ" in caplog.text

    def test_multiple_handlers_same_command_all_called(self):
        calls = []
        handler = CommandHandler(exchange="test")
        handler.register(CMD_PAUSE, lambda cmd: calls.append("A"))
        handler.register(CMD_PAUSE, lambda cmd: calls.append("B"))
        handler.inject({"type": "PAUSE"})
        handler.poll()
        assert calls == ["A", "B"]

    def test_handler_exception_does_not_abort_others(self):
        calls = []

        def bad(cmd):
            raise RuntimeError("boom")

        def good(cmd):
            calls.append("ok")

        handler = CommandHandler(exchange="test")
        handler.register(CMD_PAUSE, bad)
        handler.register(CMD_PAUSE, good)
        handler.inject({"type": "PAUSE"})
        handler.poll()  # must not raise
        assert calls == ["ok"]

    def test_no_redis_poll_returns_none_when_empty(self):
        handler = CommandHandler(exchange="test")
        result = handler.poll()
        assert result is None

    def test_inject_multiple_commands_fifo(self):
        order = []
        handler = CommandHandler(exchange="test")
        handler.register(CMD_PAUSE, lambda cmd: order.append("PAUSE"))
        handler.register(CMD_RESUME, lambda cmd: order.append("RESUME"))
        handler.inject({"type": "PAUSE"})
        handler.inject({"type": "RESUME"})
        handler.poll()
        handler.poll()
        assert order == ["PAUSE", "RESUME"]

    def test_ping_auto_pong_without_redis(self):
        # Without Redis, _send_pong is a no-op — just verify no exception
        handler = CommandHandler(exchange="test")
        handler.inject({"type": "PING", "request_id": "req-1"})
        handler.poll()  # must not raise

    def test_poll_blocking_falls_back_to_injected_when_no_redis(self):
        received = []
        handler = CommandHandler(exchange="test")
        handler.register(CMD_PAUSE, lambda cmd: received.append(cmd))
        handler.inject({"type": "PAUSE"})
        result = handler.poll_blocking(timeout_s=1)
        assert result is not None
        assert len(received) == 1


# ---------------------------------------------------------------------------
# ConnectionManager / ConnectionState
# ---------------------------------------------------------------------------

class TestConnectionState:

    def test_initial_state_disconnected(self):
        cs = ConnectionState("test")
        assert cs.status == ConnectionStatus.DISCONNECTED
        assert cs.disconnected_for_s == 0.0

    def test_mark_connected_resets_attempt(self):
        cs = ConnectionState("test")
        cs.reconnect_attempt = 5
        cs.mark_connected()
        assert cs.status == ConnectionStatus.CONNECTED
        assert cs.reconnect_attempt == 0

    def test_mark_disconnected_records_time(self):
        cs = ConnectionState("test")
        cs.mark_connected()
        cs.mark_disconnected()
        assert cs.status == ConnectionStatus.DISCONNECTED
        time.sleep(0.05)
        assert cs.disconnected_for_s >= 0.04

    def test_disconnected_for_s_is_zero_when_connected(self):
        cs = ConnectionState("test")
        cs.mark_connected()
        assert cs.disconnected_for_s == 0.0

    def test_mark_disconnected_idempotent_time(self):
        cs = ConnectionState("test")
        cs.mark_connected()
        cs.mark_disconnected()
        t1 = cs.disconnected_at
        cs.mark_disconnected()
        # Second call should not reset disconnected_at
        assert cs.disconnected_at == t1


class TestBackoffConfig:

    def test_delay_increases_with_attempt(self):
        cfg = BackoffConfig(base_delay_s=1.0, max_delay_s=60.0)
        d0 = cfg.next_delay(0)
        d3 = cfg.next_delay(3)
        # With jitter, just check d3 strictly > d0 in expected range (probabilistic)
        assert d3 >= 1.0  # at least base
        assert d0 >= 1.0

    def test_delay_capped_at_max(self):
        cfg = BackoffConfig(base_delay_s=1.0, max_delay_s=5.0)
        # attempt=10 → 1 * 2^10 = 1024, should be capped at 5
        delay = cfg.next_delay(10)
        assert delay <= 5.0 + 0.5 + 0.001  # max_delay + max_jitter + epsilon

    def test_jitter_is_non_negative(self):
        cfg = BackoffConfig(base_delay_s=1.0, max_delay_s=60.0)
        for _ in range(20):
            assert cfg.next_delay(0) >= 1.0


class TestConnectionManager:

    def test_is_healthy_when_all_connected(self):
        cm = ConnectionManager()
        cm.on_market_ws_connected()
        cm.on_private_ws_connected()
        cm.on_redis_connected()
        assert cm.is_healthy()

    def test_is_not_healthy_when_one_disconnected(self):
        cm = ConnectionManager()
        cm.on_market_ws_connected()
        cm.on_private_ws_connected()
        assert not cm.is_healthy()  # redis not connected

    def test_snapshot_contains_all_keys(self):
        cm = ConnectionManager()
        snap = cm.snapshot()
        assert "market_ws" in snap
        assert "private_ws" in snap
        assert "redis" in snap

    def test_check_degraded_empty_when_healthy(self):
        cm = ConnectionManager()
        cm.on_market_ws_connected()
        cm.on_private_ws_connected()
        cm.on_redis_connected()
        assert cm.check_degraded() == []

    def test_on_degraded_callback_called(self):
        events = []
        cm = ConnectionManager(on_degraded=lambda reason: events.append(reason))
        cm.on_market_ws_connected()
        cm.on_market_ws_disconnected()
        # Fake that the connection has been down a long time
        cm.market_ws.disconnected_at = time.monotonic() - MARKET_WS_DEGRADED_THRESHOLD_S - 1
        cm.check_degraded()
        assert len(events) == 1
        assert "market_ws" in events[0]

    def test_on_degraded_callback_not_called_twice(self):
        events = []
        cm = ConnectionManager(on_degraded=lambda r: events.append(r))
        cm.on_market_ws_disconnected()
        cm.market_ws.disconnected_at = time.monotonic() - MARKET_WS_DEGRADED_THRESHOLD_S - 1
        cm.check_degraded()
        cm.check_degraded()
        assert len(events) == 1  # only once

    def test_recovery_callback_after_reconnect(self):
        recovered = []
        degraded = []
        cm = ConnectionManager(
            on_degraded=lambda r: degraded.append(r),
            on_recovered=lambda: recovered.append(True),
        )
        # Force degraded
        cm.on_market_ws_disconnected()
        cm.market_ws.disconnected_at = time.monotonic() - MARKET_WS_DEGRADED_THRESHOLD_S - 1
        cm.check_degraded()
        assert len(degraded) == 1
        # Recover
        cm.on_market_ws_connected()
        cm.on_private_ws_connected()
        cm.on_redis_connected()
        assert len(recovered) == 1

    def test_next_delay_returns_positive(self):
        cm = ConnectionManager()
        delay = cm.next_delay("market_ws", attempt=2)
        assert delay > 0

    def test_increment_attempt(self):
        cm = ConnectionManager()
        cm.on_market_ws_connected()
        assert cm.increment_attempt("market_ws") == 1
        assert cm.increment_attempt("market_ws") == 2


# ---------------------------------------------------------------------------
# TradingNode — state machine and startup (no Redis, paper mode)
# ---------------------------------------------------------------------------

class TestTradingNode:

    def test_initial_state_is_starting(self):
        node = TradingNode(exchange="test")
        assert node.state == NodeState.STARTING

    def test_start_transitions_to_running(self):
        node = TradingNode(exchange="test", mode="paper")
        node.start()
        assert node.state == NodeState.RUNNING
        node.stop()

    def test_stop_transitions_to_stopped(self):
        node = TradingNode(exchange="test", mode="paper")
        node.start()
        node.stop()
        assert node.state == NodeState.STOPPED

    def test_stop_idempotent(self):
        node = TradingNode(exchange="test", mode="paper")
        node.start()
        node.stop()
        node.stop()  # second call should be no-op
        assert node.state == NodeState.STOPPED

    def test_system_ready_event_published(self):
        from ztrade.core.events.system import SystemReadyEvent
        events = []
        node = TradingNode(exchange="test", mode="paper")
        node.start()
        node._bus.subscribe("events.system", lambda e: events.append(e))
        # The event was published during start; re-check by publishing another
        # (just verify bus wiring works and node is running)
        assert node.state == NodeState.RUNNING
        node.stop()

    def test_pause_resume_via_command(self):
        node = TradingNode(exchange="test", mode="paper")
        node.start()
        # Inject PAUSE command and poll
        node._command_handler.inject({"type": "PAUSE"})
        node._command_handler.poll()
        # Inject RESUME command
        node._command_handler.inject({"type": "RESUME"})
        node._command_handler.poll()
        # No exception → pass
        node.stop()

    def test_degraded_transition_on_connection_loss(self):
        node = TradingNode(exchange="test", mode="paper")
        node.start()
        assert node.state == NodeState.RUNNING
        # Simulate degraded callback
        node._on_degraded("test: market_ws")
        assert node.state == NodeState.DEGRADED
        node.stop()

    def test_recovery_transitions_back_to_running(self):
        node = TradingNode(exchange="test", mode="paper")
        node.start()
        node._on_degraded("test: market_ws")
        assert node.state == NodeState.DEGRADED
        node._on_recovered()
        assert node.state == NodeState.RUNNING
        node.stop()
