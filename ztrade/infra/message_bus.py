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
import threading
from typing import Any, Callable

from ztrade.core.interfaces import IMessageBus

logger = logging.getLogger(__name__)


def _is_wildcard(topic: str) -> bool:
    return "*" in topic or "?" in topic


class SyncMessageBus(IMessageBus):
    """Thread-safe synchronous message bus with optimized topic matching.

    Exact topics are stored in a dict for O(1) lookup.
    Wildcard patterns (containing * or ?) are stored separately and
    matched via fnmatch only when needed.

    All handler invocations are synchronous and direct.
    Handler exceptions are logged and re-raised to the publisher.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._exact_handlers: dict[str, list[Callable]] = {}
        self._wildcard_patterns: list[tuple[str, Callable]] = []

    def subscribe(self, topic: str, handler: Callable) -> None:
        with self._lock:
            if _is_wildcard(topic):
                if (topic, handler) not in self._wildcard_patterns:
                    self._wildcard_patterns.append((topic, handler))
                    logger.debug("Subscribed %s to wildcard topic '%s'", handler.__name__, topic)
            else:
                if topic not in self._exact_handlers:
                    self._exact_handlers[topic] = []
                if handler not in self._exact_handlers[topic]:
                    self._exact_handlers[topic].append(handler)
                    logger.debug("Subscribed %s to topic '%s'", handler.__name__, topic)

    def unsubscribe(self, topic: str, handler: Callable) -> None:
        with self._lock:
            if _is_wildcard(topic):
                try:
                    self._wildcard_patterns.remove((topic, handler))
                    logger.debug("Unsubscribed %s from wildcard topic '%s'", handler.__name__, topic)
                except ValueError:
                    pass
            else:
                if topic in self._exact_handlers:
                    try:
                        self._exact_handlers[topic].remove(handler)
                        logger.debug("Unsubscribed %s from topic '%s'", handler.__name__, topic)
                    except ValueError:
                        pass

    def publish(self, topic: str, event: Any) -> None:
        # Snapshot handlers under lock, execute outside lock
        with self._lock:
            handlers: list[Callable] = list(self._exact_handlers.get(topic, []))
            for pattern, handler in self._wildcard_patterns:
                if fnmatch.fnmatch(topic, pattern):
                    handlers.append(handler)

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

    @property
    def topics(self) -> list[str]:
        """Return all registered topics (for testing/debugging)."""
        with self._lock:
            exact = list(self._exact_handlers.keys())
            wildcard = list({p for p, _ in self._wildcard_patterns})
            return exact + wildcard


# Backward-compatible aliases
MessageBus = SyncMessageBus
LiveMessageBus = SyncMessageBus
BacktestMessageBus = SyncMessageBus
