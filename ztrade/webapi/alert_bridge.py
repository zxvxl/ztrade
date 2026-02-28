"""Bridge Redis Pub/Sub alerts to WebSocket clients."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


class AlertBridge:
    """Subscribe to pub:{node_id}:alert and forward alerts to WebSocket clients."""

    def __init__(self, redis_client: Any, node_id: str, ws_manager: Any) -> None:
        self._redis = redis_client
        self._node_id = node_id
        self._ws_manager = ws_manager
        self._task: Optional[asyncio.Task] = None
        self._running = False

    async def start(self) -> None:
        if self._redis is None:
            return
        self._running = True
        self._task = asyncio.create_task(self._listen_loop())

    async def _listen_loop(self) -> None:
        """Subscribe to pub:{node_id}:alert and forward to WS clients."""
        from ztrade.infra.cache import CacheKey

        channel = CacheKey.pub_alert(self._node_id)
        pubsub = self._redis.pubsub()
        pubsub.subscribe(channel)
        try:
            while self._running:
                msg = pubsub.get_message(timeout=1.0)
                if msg and msg["type"] == "message":
                    try:
                        data = json.loads(msg["data"])
                    except (json.JSONDecodeError, TypeError):
                        logger.warning("Invalid alert payload on channel %s", channel)
                        continue
                    await self._ws_manager.broadcast({"type": "alert", "data": data})
                await asyncio.sleep(0.1)
        except asyncio.CancelledError:
            pass
        except Exception:
            logger.error("AlertBridge listen loop error", exc_info=True)
        finally:
            try:
                pubsub.unsubscribe()
                pubsub.close()
            except Exception:
                pass

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
