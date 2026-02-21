"""ConnectionManager — WebSocket reconnection with exponential backoff.

Reference: ADR-013 §连接层异常处理

Tracks health of:
  - Market WebSocket  (行情)   → DEGRADED if down > 5 min
  - Private WebSocket (订单)   → DEGRADED if down > 2 min
  - Redis             (状态)   → DEGRADED if down > reconnect threshold

Reconnection formula (ADR-013):
  delay = min(base × 2^attempt, max_delay) + jitter(0-500ms)

ConnectionManager is synchronous for testing; Live mode wraps it in asyncio tasks.
"""

from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# DEGRADED thresholds (seconds)
MARKET_WS_DEGRADED_THRESHOLD_S = 5 * 60    # 5 minutes
PRIVATE_WS_DEGRADED_THRESHOLD_S = 2 * 60   # 2 minutes

# Backoff parameters (ADR-013)
_JITTER_MAX_MS = 500


class ConnectionStatus(str, Enum):
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    RECONNECTING = "reconnecting"


@dataclass
class ConnectionState:
    """Health state for a single connection."""

    name: str
    status: ConnectionStatus = ConnectionStatus.DISCONNECTED
    last_connected_at: Optional[float] = None  # monotonic
    disconnected_at: Optional[float] = None    # monotonic
    reconnect_attempt: int = 0
    last_message_at: Optional[float] = None

    def mark_connected(self) -> None:
        now = time.monotonic()
        self.status = ConnectionStatus.CONNECTED
        self.last_connected_at = now
        self.disconnected_at = None
        self.reconnect_attempt = 0
        self.last_message_at = now

    def mark_disconnected(self) -> None:
        if self.status != ConnectionStatus.DISCONNECTED:
            self.disconnected_at = time.monotonic()
        self.status = ConnectionStatus.DISCONNECTED

    def mark_message_received(self) -> None:
        self.last_message_at = time.monotonic()

    @property
    def disconnected_for_s(self) -> float:
        """Seconds since disconnection (0 if currently connected)."""
        if self.status == ConnectionStatus.CONNECTED:
            return 0.0
        if self.disconnected_at is None:
            return 0.0
        return time.monotonic() - self.disconnected_at


@dataclass
class BackoffConfig:
    """Exponential backoff configuration."""

    base_delay_s: float = 1.0
    max_delay_s: float = 60.0
    max_retries: int = -1   # -1 = infinite

    def next_delay(self, attempt: int) -> float:
        """Calculate next backoff delay with jitter."""
        delay = min(self.base_delay_s * (2 ** attempt), self.max_delay_s)
        jitter = random.randint(0, _JITTER_MAX_MS) / 1000
        return delay + jitter


class ConnectionManager:
    """Tracks and manages connection health for all node connections.

    Designed for composition: callers invoke mark_connected() / mark_disconnected()
    after actual WebSocket/Redis operations; ConnectionManager computes
    health state and emits DEGRADED callbacks.

    Args:
        on_degraded:  Called when any connection exceeds its threshold.
        on_recovered: Called when all connections are healthy again.
    """

    def __init__(
        self,
        on_degraded: Optional[Callable[[str], None]] = None,
        on_recovered: Optional[Callable[[], None]] = None,
    ) -> None:
        self._on_degraded = on_degraded
        self._on_recovered = on_recovered
        self._was_degraded = False

        self.market_ws = ConnectionState("market_ws")
        self.private_ws = ConnectionState("private_ws")
        self.redis = ConnectionState("redis")

        # Backoff configs per connection type
        self._backoff: dict[str, BackoffConfig] = {
            "market_ws":  BackoffConfig(base_delay_s=1.0, max_delay_s=60.0),
            "private_ws": BackoffConfig(base_delay_s=1.0, max_delay_s=30.0),
            "redis":      BackoffConfig(base_delay_s=1.0, max_delay_s=30.0),
        }

    # ---- Connection state updates -----------------------------------------

    def on_market_ws_connected(self) -> None:
        self.market_ws.mark_connected()
        logger.info("Market WebSocket connected")
        self._check_recovery()

    def on_market_ws_disconnected(self) -> None:
        self.market_ws.mark_disconnected()
        logger.warning("Market WebSocket disconnected")

    def on_private_ws_connected(self) -> None:
        self.private_ws.mark_connected()
        logger.info("Private WebSocket connected")
        self._check_recovery()

    def on_private_ws_disconnected(self) -> None:
        self.private_ws.mark_disconnected()
        logger.warning("Private WebSocket disconnected (high priority reconnect)")

    def on_redis_connected(self) -> None:
        self.redis.mark_connected()
        logger.info("Redis connected")
        self._check_recovery()

    def on_redis_disconnected(self) -> None:
        self.redis.mark_disconnected()
        logger.warning("Redis disconnected")

    def on_market_message_received(self) -> None:
        self.market_ws.mark_message_received()

    def on_private_message_received(self) -> None:
        self.private_ws.mark_message_received()

    # ---- Backoff helpers --------------------------------------------------

    def next_delay(self, connection_name: str, attempt: int) -> float:
        """Get next backoff delay for a connection type."""
        cfg = self._backoff.get(connection_name, BackoffConfig())
        delay = cfg.next_delay(attempt)
        logger.debug(
            "Backoff %s attempt=%d delay=%.2fs", connection_name, attempt, delay
        )
        return delay

    def increment_attempt(self, connection_name: str) -> int:
        """Increment and return the reconnect attempt counter."""
        conn = self._get_conn(connection_name)
        if conn:
            conn.reconnect_attempt += 1
            return conn.reconnect_attempt
        return 0

    # ---- Health check -----------------------------------------------------

    def check_degraded(self) -> list[str]:
        """Return list of connection names that exceed their DEGRADED threshold."""
        degraded: list[str] = []

        if self.market_ws.disconnected_for_s > MARKET_WS_DEGRADED_THRESHOLD_S:
            degraded.append("market_ws")

        if self.private_ws.disconnected_for_s > PRIVATE_WS_DEGRADED_THRESHOLD_S:
            degraded.append("private_ws")

        if degraded and not self._was_degraded:
            self._was_degraded = True
            reason = f"Connections degraded: {', '.join(degraded)}"
            logger.warning("Node entering DEGRADED: %s", reason)
            if self._on_degraded:
                self._on_degraded(reason)

        return degraded

    def is_healthy(self) -> bool:
        """True if all critical connections are healthy."""
        return (
            self.market_ws.status == ConnectionStatus.CONNECTED
            and self.private_ws.status == ConnectionStatus.CONNECTED
            and self.redis.status == ConnectionStatus.CONNECTED
        )

    def snapshot(self) -> dict:
        """Return JSON-serializable connection status snapshot (for Redis)."""
        return {
            "market_ws": self.market_ws.status.value,
            "private_ws": self.private_ws.status.value,
            "redis": self.redis.status.value,
        }

    # ---- Internal ---------------------------------------------------------

    def _check_recovery(self) -> None:
        if self._was_degraded and self.is_healthy():
            self._was_degraded = False
            logger.info("All connections recovered — exiting DEGRADED")
            if self._on_recovered:
                self._on_recovered()

    def _get_conn(self, name: str) -> Optional[ConnectionState]:
        return {"market_ws": self.market_ws,
                "private_ws": self.private_ws,
                "redis": self.redis}.get(name)
