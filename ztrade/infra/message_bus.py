"""MessageBus — intra-process event routing with wildcard topic matching.

Reference: ADR-018-S1 §2, §3, §4

Single implementation used by both Backtest and Live/Paper modes.
Handlers are invoked synchronously and in registration order.

Topic naming convention:
- events.order.{strategy_id}
- events.position.{strategy_id}
- events.candle.{instrument_id}.{interval}
- events.signal.{strategy_id}
- events.risk_decision.{strategy_id}
- events.system
- events.system.alert
- events.alert

Exception policy:
  Handler failures are logged AND re-raised.  The caller (engine that
  published the event) is responsible for deciding how to handle them.
  This prevents silent event loss on the critical path.
"""

from __future__ import annotations

import fnmatch
import logging
from typing import Any, Callable

from ztrade.core.interfaces import IMessageBus

logger = logging.getLogger(__name__)


class MessageBus(IMessageBus):
    """Synchronous message bus with wildcard topic matching.

    All handler invocations are synchronous and direct.
    Handler exceptions are logged and re-raised to the publisher.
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
                raise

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


# Backward-compatible aliases
BacktestMessageBus = MessageBus
LiveMessageBus = MessageBus
