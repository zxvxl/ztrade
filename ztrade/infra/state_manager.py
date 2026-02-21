"""StateManager implementations for cross-process state synchronization.

Reference: ADR-003 (Redis data flow), ADR-018-S1 §5

Two implementations:
- RedisStateManager: writes state to Redis, publishes events via Pub/Sub (Live/Paper)
- NullStateManager: no-op for Backtest mode (no Redis interaction)

Redis key conventions (from ADR-003 + naming-convention.md):
- state:{exchange}:position:{symbol}  - position state
- state:{exchange}:account            - account state
- state:{exchange}:order:{id}         - individual order state
- pub:{exchange}:{event_type}         - event Pub/Sub channel
"""

from __future__ import annotations

import json
import logging
from decimal import Decimal
from typing import Any

from ztrade.core.interfaces import IStateManager

logger = logging.getLogger(__name__)


class _DecimalEncoder(json.JSONEncoder):
    """JSON encoder that handles Decimal values."""

    def default(self, o: Any) -> Any:
        if isinstance(o, Decimal):
            return str(o)
        return super().default(o)


def _to_dict(obj: Any) -> dict[str, Any]:
    """Convert an entity to a dict suitable for Redis storage."""
    if hasattr(obj, "to_dict"):
        return obj.to_dict()
    if hasattr(obj, "__dict__"):
        return {k: str(v) if isinstance(v, Decimal) else v for k, v in obj.__dict__.items()}
    return {"value": str(obj)}


def _to_json(data: Any) -> str:
    """Serialize data to JSON string."""
    if isinstance(data, str):
        return data
    if hasattr(data, "to_json"):
        return data.to_json()
    if hasattr(data, "to_dict"):
        return json.dumps(data.to_dict(), cls=_DecimalEncoder)
    return json.dumps(data, cls=_DecimalEncoder, default=str)


class RedisStateManager(IStateManager):
    """Synchronizes Trading Node state to Redis for cross-process visibility.

    All Redis operations use redis-py with connection pool reuse.
    The redis_client should be a redis.Redis instance from a shared pool.
    """

    def __init__(self, redis_client: Any) -> None:
        self._redis = redis_client

    def sync_position(self, exchange: str, position: Any) -> None:
        symbol = self._get_symbol(position)
        key = f"state:{exchange}:position:{symbol}"
        try:
            self._redis.hset(key, mapping=self._str_values(_to_dict(position)))
        except Exception:
            logger.error("Failed to sync position %s to Redis", symbol, exc_info=True)

    def sync_account(self, exchange: str, account: Any) -> None:
        key = f"state:{exchange}:account"
        try:
            self._redis.hset(key, mapping=self._str_values(_to_dict(account)))
        except Exception:
            logger.error("Failed to sync account to Redis", exc_info=True)

    def sync_order(self, exchange: str, order: Any) -> None:
        order_id = self._get_order_id(order)
        key = f"state:{exchange}:order:{order_id}"
        try:
            self._redis.hset(key, mapping=self._str_values(_to_dict(order)))
        except Exception:
            logger.error("Failed to sync order %s to Redis", order_id, exc_info=True)

    def publish_event(self, exchange: str, event_type: str, data: Any) -> None:
        channel = f"pub:{exchange}:{event_type}"
        try:
            self._redis.publish(channel, _to_json(data))
        except Exception:
            logger.error(
                "Failed to publish event to channel '%s'", channel, exc_info=True
            )

    @staticmethod
    def _get_symbol(position: Any) -> str:
        if hasattr(position, "instrument_id"):
            return str(position.instrument_id)
        if hasattr(position, "symbol"):
            return str(position.symbol)
        if isinstance(position, dict):
            return str(position.get("instrument_id") or position.get("symbol", "unknown"))
        return "unknown"

    @staticmethod
    def _get_order_id(order: Any) -> str:
        if hasattr(order, "client_order_id"):
            return str(order.client_order_id)
        if isinstance(order, dict):
            return str(order.get("client_order_id", "unknown"))
        return "unknown"

    @staticmethod
    def _str_values(d: dict) -> dict[str, str]:
        """Redis HSET requires string values."""
        return {str(k): str(v) for k, v in d.items()}


class NullStateManager(IStateManager):
    """No-op state manager for Backtest mode.

    All methods silently do nothing, avoiding Redis dependency during backtests.
    """

    def sync_position(self, exchange: str, position: Any) -> None:
        pass

    def sync_account(self, exchange: str, account: Any) -> None:
        pass

    def sync_order(self, exchange: str, order: Any) -> None:
        pass

    def publish_event(self, exchange: str, event_type: str, data: Any) -> None:
        pass
