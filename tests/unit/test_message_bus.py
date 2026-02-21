"""Unit tests for MessageBus implementations."""

import pytest

from ztrade.infra.message_bus import BacktestMessageBus, LiveMessageBus


class TestBacktestMessageBus:

    def test_subscribe_and_publish(self):
        bus = BacktestMessageBus()
        received = []
        bus.subscribe("events.order.strat1", lambda e: received.append(e))
        bus.publish("events.order.strat1", "event_a")
        assert received == ["event_a"]

    def test_no_handler_no_error(self):
        bus = BacktestMessageBus()
        bus.publish("events.order.strat1", "event_a")  # should not raise

    def test_multiple_handlers(self):
        bus = BacktestMessageBus()
        results = []
        bus.subscribe("topic", lambda e: results.append(f"h1:{e}"))
        bus.subscribe("topic", lambda e: results.append(f"h2:{e}"))
        bus.publish("topic", "x")
        assert "h1:x" in results
        assert "h2:x" in results

    def test_unsubscribe(self):
        bus = BacktestMessageBus()
        results = []
        handler = lambda e: results.append(e)
        bus.subscribe("topic", handler)
        bus.unsubscribe("topic", handler)
        bus.publish("topic", "x")
        assert results == []

    def test_unsubscribe_nonexistent_no_error(self):
        bus = BacktestMessageBus()
        bus.unsubscribe("nonexistent", lambda e: None)  # should not raise

    def test_wildcard_subscription(self):
        bus = BacktestMessageBus()
        received = []
        bus.subscribe("events.candle.*", lambda e: received.append(e))
        bus.publish("events.candle.BTCUSDT.1m", "candle_a")
        bus.publish("events.candle.ETHUSDT.1m", "candle_b")
        assert "candle_a" in received
        assert "candle_b" in received

    def test_wildcard_does_not_match_non_matching(self):
        bus = BacktestMessageBus()
        received = []
        bus.subscribe("events.candle.*", lambda e: received.append(e))
        bus.publish("events.order.strat1", "order_event")
        assert received == []

    def test_send_routes_via_publish(self):
        bus = BacktestMessageBus()
        received = []
        bus.subscribe("commands.order.strat1", lambda e: received.append(e))
        bus.send("commands.order.strat1", "cmd_x")
        assert received == ["cmd_x"]

    def test_handler_failure_does_not_block_others(self):
        bus = BacktestMessageBus()
        results = []

        def bad_handler(e):
            raise RuntimeError("boom")

        def good_handler(e):
            results.append(e)

        bus.subscribe("topic", bad_handler)
        bus.subscribe("topic", good_handler)
        bus.publish("topic", "event")
        assert results == ["event"]  # good handler still ran

    def test_duplicate_subscribe_ignored(self):
        bus = BacktestMessageBus()
        count = [0]
        handler = lambda e: count.__setitem__(0, count[0] + 1)
        bus.subscribe("topic", handler)
        bus.subscribe("topic", handler)  # duplicate
        bus.publish("topic", "x")
        assert count[0] == 1  # called only once

    def test_topics_property(self):
        bus = BacktestMessageBus()
        bus.subscribe("events.candle.*", lambda e: None)
        bus.subscribe("events.order.strat1", lambda e: None)
        assert "events.candle.*" in bus.topics
        assert "events.order.strat1" in bus.topics


class TestLiveMessageBus:
    """LiveMessageBus shares the same logic; smoke-test key behaviours."""

    def test_subscribe_and_publish(self):
        bus = LiveMessageBus()
        received = []
        bus.subscribe("topic", lambda e: received.append(e))
        bus.publish("topic", "hello")
        assert received == ["hello"]

    def test_wildcard_subscription(self):
        bus = LiveMessageBus()
        received = []
        bus.subscribe("events.signal.*", lambda e: received.append(e))
        bus.publish("events.signal.strat1", "sig_a")
        assert received == ["sig_a"]
