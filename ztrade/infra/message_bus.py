"""MessageBus implementations for intra-process event routing.

Reference: ADR-018-S1 §2, §3, §4

Two implementations:
- LiveMessageBus: asyncio-aware, used in Live/Paper mode
- BacktestMessageBus: synchronous direct-call, used in Backtest mode

Topic naming convention:
- events.order.{strategy_id}
- events.position.{strategy_id}
- events.candle.{instrument_id}.{interval}
- commands.order.{strategy_id}
"""

from __future__ import annotations

import fnmatch
import logging
from typing import Any, Callable

from ztrade.core.interfaces import IMessageBus

logger = logging.getLogger(__name__)


class BacktestMessageBus(IMessageBus):
    """Synchronous message bus for Backtest mode.

    All handler invocations are synchronous and direct.
    Single handler failure does not block other handlers.
    """

    def __init__(self) -> None:
        self._handlers: dict[str, list[Callable]] = {}

    def subscribe(self, topic: str, handler: Callable) -> None:
        if topic not in self._handlers:
            self._handlers[topic] = []
        if handler not in self._handlers[topic]:
            self._handlers[topic].append(handler)
            logger.debug("Subscribed %s to topic '%s'", handler.__name__, topic)

    def unsubscribe(self, topic: str, handler: Callable) -> None:
        if topic in self._handlers:
            try:
                self._handlers[topic].remove(handler)
                logger.debug("Unsubscribed %s from topic '%s'", handler.__name__, topic)
            except ValueError:
                pass

    def publish(self, topic: str, event: Any) -> None:
        handlers = self._resolve_handlers(topic)
        if not handlers:
            logger.debug("No handlers for topic '%s'", topic)
            return
        for handler in handlers:
            try:
                handler(event)
            except Exception:
                logger.error(
                    "Handler %s failed for topic '%s'",
                    handler.__name__,
                    topic,
                    exc_info=True,
                )

    def send(self, target: str, message: Any) -> None:
        self.publish(target, message)

    def _resolve_handlers(self, topic: str) -> list[Callable]:
        """Resolve handlers for a topic, including wildcard matches."""
        handlers: list[Callable] = []
        for pattern, pattern_handlers in self._handlers.items():
            if pattern == topic or ("*" in pattern and fnmatch.fnmatch(topic, pattern)):
                handlers.extend(pattern_handlers)
        return handlers

    @property
    def topics(self) -> list[str]:
        """Return all registered topics (for testing/debugging)."""
        return list(self._handlers.keys())


class LiveMessageBus(IMessageBus):
    """Asyncio-aware message bus for Live/Paper mode.

    Handlers are invoked synchronously within the event loop to maintain
    ordering guarantees. The bus itself does not introduce asyncio;
    WebSocket callbacks should enqueue events to a queue consumed by
    a single processing thread/task that then publishes to this bus.

    Reference: ADR-018-S1 §4
    """

    def __init__(self) -> None:
        self._handlers: dict[str, list[Callable]] = {}

    def subscribe(self, topic: str, handler: Callable) -> None:
        if topic not in self._handlers:
            self._handlers[topic] = []
        if handler not in self._handlers[topic]:
            self._handlers[topic].append(handler)
            logger.debug("Subscribed %s to topic '%s'", handler.__name__, topic)

    def unsubscribe(self, topic: str, handler: Callable) -> None:
        if topic in self._handlers:
            try:
                self._handlers[topic].remove(handler)
                logger.debug("Unsubscribed %s from topic '%s'", handler.__name__, topic)
            except ValueError:
                pass

    def publish(self, topic: str, event: Any) -> None:
        handlers = self._resolve_handlers(topic)
        if not handlers:
            logger.debug("No handlers for topic '%s'", topic)
            return
        for handler in handlers:
            try:
                handler(event)
            except Exception:
                logger.error(
                    "Handler %s failed for topic '%s'",
                    handler.__name__,
                    topic,
                    exc_info=True,
                )

    def send(self, target: str, message: Any) -> None:
        self.publish(target, message)

    def _resolve_handlers(self, topic: str) -> list[Callable]:
        """Resolve handlers for a topic, including wildcard matches."""
        handlers: list[Callable] = []
        for pattern, pattern_handlers in self._handlers.items():
            if pattern == topic or ("*" in pattern and fnmatch.fnmatch(topic, pattern)):
                handlers.extend(pattern_handlers)
        return handlers

    @property
    def topics(self) -> list[str]:
        """Return all registered topics (for testing/debugging)."""
        return list(self._handlers.keys())
