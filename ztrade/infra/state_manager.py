"""StateManager implementations for cross-process state synchronization.

Reference: ADR-003 (Redis data flow), ADR-018-S1 §5

Two implementations:
- RedisStateManager: writes state to Redis, publishes events via Pub/Sub (Live/Paper)
- NullStateManager: no-op for Backtest mode (no Redis interaction)

Redis key conventions (using CacheKey with node_id):
- state:{node_id}:position:{symbol}  - position state
- state:{node_id}:account            - account state
- state:{node_id}:order:{id}         - individual order state
- pub:{node_id}:alert                - alert Pub/Sub channel
"""

from __future__ import annotations

import json
import logging
from decimal import Decimal
from typing import Any

from ztrade.core.interfaces import IStateManager
from ztrade.infra.cache import CacheKey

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

    Note: All methods accept node_id (e.g. "binance_live") as the first
    parameter. For backward compatibility, the parameter is still named
    "exchange" in the interface but callers should pass node_id.
    """

    def __init__(self, redis_client: Any) -> None:
        self._redis = redis_client

    def sync_position(self, exchange: str, position: Any) -> None:
        symbol = self._get_symbol(position)
        key = CacheKey.position(exchange, symbol)
        try:
            self._redis.hset(key, mapping=self._str_values(_to_dict(position)))
        except Exception:
            logger.error("Failed to sync position %s to Redis", symbol, exc_info=True)

    def sync_account(self, exchange: str, account: Any) -> None:
        key = CacheKey.account(exchange)
        try:
            self._redis.hset(key, mapping=self._str_values(_to_dict(account)))
        except Exception:
            logger.error("Failed to sync account to Redis", exc_info=True)

    def sync_order(self, exchange: str, order: Any) -> None:
        order_id = self._get_order_id(order)
        key = CacheKey.order(exchange, order_id)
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

    def sync_protection(self, exchange: str, position_id: str, data: dict) -> None:
        """Persist Protection record so it survives node restart."""
        key = CacheKey.bracket(exchange, position_id)
        try:
            self._redis.hset(key, mapping=self._str_values(data))
        except Exception:
            logger.error(
                "Failed to sync protection %s to Redis", position_id, exc_info=True
            )

    def remove_protection(self, exchange: str, position_id: str) -> None:
        """Delete Protection record when position is closed."""
        key = CacheKey.bracket(exchange, position_id)
        try:
            self._redis.delete(key)
        except Exception:
            logger.error(
                "Failed to remove protection %s from Redis", position_id, exc_info=True
            )

    def recover_protections(self, exchange: str) -> list[dict]:
        """Scan and return all persisted Protection records for this node."""
        results: list[dict] = []
        prefix = CacheKey.bracket_pattern(exchange)
        try:
            cursor = 0
            while True:
                cursor, keys = self._redis.scan(cursor=cursor, match=prefix, count=100)
                for key in keys:
                    data = self._redis.hgetall(key)
                    if data:
                        decoded = {
                            (k.decode() if isinstance(k, bytes) else k):
                            (v.decode() if isinstance(v, bytes) else v)
                            for k, v in data.items()
                        }
                        results.append(decoded)
                if cursor == 0:
                    break
        except Exception:
            logger.error("Failed to recover protections from Redis", exc_info=True)
        return results

    def publish_alert(self, node_id: str, alert_data: dict) -> None:
        """Publish alert via dedicated Pub/Sub channel."""
        channel = CacheKey.pub_alert(node_id)
        try:
            self._redis.publish(channel, json.dumps(alert_data, cls=_DecimalEncoder, default=str))
        except Exception:
            logger.error("Failed to publish alert to %s", channel, exc_info=True)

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

    def sync_protection(self, exchange: str, position_id: str, data: dict) -> None:
        pass

    def remove_protection(self, exchange: str, position_id: str) -> None:
        pass
