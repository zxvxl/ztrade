"""Core interfaces for Z-Trade system.

All components depend on these abstractions, never on concrete implementations.
This enables seamless switching between Live, Backtest, and Paper modes.

Reference: SYSTEM_ARCHITECTURE_v7.md §7.2 (组件对应关系)
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Callable


class IClock(ABC):
    """Unified time source for all components.

    All components MUST obtain time through IClock, never via datetime.now() directly.
    This ensures backtest determinism and live/backtest code parity.

    Reference: SYSTEM_ARCHITECTURE_v7.md §7.6 (时钟规则)

    Implementations:
        - SystemClock: wraps datetime.now(UTC) for Live/Paper mode
        - SimulatedClock: manually advanced for Backtest mode
    """

    @abstractmethod
    def timestamp_ms(self) -> int:
        """Return current time as milliseconds since epoch."""

    @abstractmethod
    def utc_now(self) -> datetime:
        """Return current time as UTC datetime."""


class IDataSource(ABC):
    """Provides candlestick (K-line) data to the engine.

    Implementations:
        - MarketDataAdapter: WebSocket feed for Live/Paper
        - HistoricalDataSource: Parquet file reader for Backtest
    """

    @abstractmethod
    async def subscribe(self, instrument_id: str, interval: str) -> None:
        """Subscribe to K-line updates for an instrument/interval pair."""

    @abstractmethod
    async def get_historical_candles(
        self, instrument_id: str, interval: str, start_ms: int, end_ms: int
    ) -> list:
        """Fetch historical K-line data within a time range (ms)."""


class IExecutor(ABC):
    """Executes order operations against an exchange or simulator.

    Reference: SYSTEM_ARCHITECTURE_v7.md §7.2, §11 (异常处理)

    Implementations:
        - ExecutionAdapter: submits to real exchange API (Live)
        - BacktestExecutor: simulated order matching (Backtest)
        - PaperExecutor: simulated execution with live data (Paper)
    """

    @abstractmethod
    def submit_order(self, order: Any) -> None:
        """Submit an order for execution."""

    @abstractmethod
    def cancel_order(self, client_order_id: str) -> None:
        """Cancel an existing order by client_order_id."""


class IMessageBus(ABC):
    """Intra-process event bus for decoupled component communication.

    The MessageBus is synchronous within the Trading Node process.
    Cross-process communication is handled by StateManager via Redis.

    Reference: ADR-018-S1 §2

    Implementations:
        - LiveMessageBus: asyncio-aware in-process pub/sub (Live/Paper)
        - BacktestMessageBus: synchronous direct-call (Backtest)
    """

    @abstractmethod
    def subscribe(self, topic: str, handler: Callable) -> None:
        """Subscribe a handler to a topic."""

    @abstractmethod
    def unsubscribe(self, topic: str, handler: Callable) -> None:
        """Unsubscribe a handler from a topic."""

    @abstractmethod
    def publish(self, topic: str, event: Any) -> None:
        """Publish an event to all subscribers of a topic."""

    @abstractmethod
    def send(self, target: str, message: Any) -> None:
        """Point-to-point message delivery."""


class IStateManager(ABC):
    """Cross-process state synchronization via Redis.

    Reference: ADR-003 (Redis data flow), ADR-018-S1 §5

    Implementations:
        - RedisStateManager: real Redis operations (Live/Paper)
        - NullStateManager: no-op (Backtest)
    """

    @abstractmethod
    def sync_position(self, exchange: str, position: Any) -> None:
        """Sync position state: SET state:{exchange}:position:{symbol}."""

    @abstractmethod
    def sync_account(self, exchange: str, account: dict) -> None:
        """Sync account state: SET state:{exchange}:account."""

    @abstractmethod
    def sync_order(self, exchange: str, order: Any) -> None:
        """Sync active order state to Redis."""

    @abstractmethod
    def publish_event(self, exchange: str, event_type: str, data: dict) -> None:
        """Publish event via Redis Pub/Sub: PUBLISH pub:{exchange}:{event_type}."""

    @abstractmethod
    def sync_protection(self, exchange: str, position_id: str, data: dict) -> None:
        """Persist a Protection record: HSET state:{exchange}:protection:{position_id}."""

    @abstractmethod
    def remove_protection(self, exchange: str, position_id: str) -> None:
        """Delete a Protection record: DEL state:{exchange}:protection:{position_id}."""


__all__ = [
    "IClock",
    "IDataSource",
    "IExecutor",
    "IMessageBus",
    "IStateManager",
]
