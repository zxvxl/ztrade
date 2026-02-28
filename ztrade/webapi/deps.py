"""FastAPI dependency injection — NodeRegistry and Redis."""

from __future__ import annotations

import json
import time
from typing import Any, Optional

from fastapi import HTTPException

from ztrade.infra.cache import CacheKey
from ztrade.webapi.schemas import ConnectionSnapshot, NodeStatus

# ---------------------------------------------------------------------------
# Global singletons (populated at app startup)
# ---------------------------------------------------------------------------

_redis_client: Optional[Any] = None
_node_registry: dict[str, Any] = {}   # node_id -> TradingNode instance
_decision_store: Optional[Any] = None
_audit_logger: Optional[Any] = None


def configure(
    redis_client: Optional[Any] = None,
    nodes: Optional[dict] = None,
    decision_store: Optional[Any] = None,
    audit_logger: Optional[Any] = None,
) -> None:
    """Inject dependencies at startup."""
    global _redis_client, _node_registry, _decision_store, _audit_logger
    if redis_client is not None:
        _redis_client = redis_client
    if nodes:
        _node_registry.update(nodes)
    if decision_store is not None:
        _decision_store = decision_store
    if audit_logger is not None:
        _audit_logger = audit_logger


def register_node(node_id: str, node: Any) -> None:
    """Register a node. key = node_id (e.g. 'binance_live')."""
    _node_registry[node_id] = node

    # Initialize EventBridge for WebSocket event broadcasting
    try:
        from ztrade.webapi.event_bridge import EventBridge, set_event_bridge
        from ztrade.webapi.ws_manager import manager

        bus = getattr(node, "_bus", None)
        if bus:
            bridge = EventBridge(bus=bus)
            # Set broadcast function to ws_manager.broadcast
            import asyncio

            async def broadcast_fn(message: dict):
                await manager.broadcast(message)

            bridge.set_broadcast_fn(broadcast_fn)
            bridge.subscribe()
            set_event_bridge(bridge)
    except Exception as e:
        import logging
        logging.getLogger(__name__).warning("Failed to initialize EventBridge for %s: %s", node_id, e)


def unregister_node(node_id: str) -> None:
    _node_registry.pop(node_id, None)


# ---------------------------------------------------------------------------
# FastAPI dependency functions
# ---------------------------------------------------------------------------

def get_redis() -> Optional[Any]:
    return _redis_client


def get_registry() -> dict[str, Any]:
    return _node_registry


def get_decision_store() -> Optional[Any]:
    return _decision_store


def get_audit_logger() -> Optional[Any]:
    return _audit_logger


# ---------------------------------------------------------------------------
# State helpers
# ---------------------------------------------------------------------------

def _redis_node_status(redis, node_id: str) -> Optional[NodeStatus]:
    """Read node state from Redis hash state:{node_id}."""
    try:
        key = CacheKey.state(node_id)
        data = redis.hgetall(key)
        if not data:
            return None
        # Decode bytes if needed
        decoded = {
            (k.decode() if isinstance(k, bytes) else k):
            (v.decode() if isinstance(v, bytes) else v)
            for k, v in data.items()
        }
        heartbeat_ms = int(decoded.get("heartbeat", 0))
        heartbeat_ago = (time.time() * 1000 - heartbeat_ms) / 1000 if heartbeat_ms else None
        snap = ConnectionSnapshot(
            market_ws=decoded.get("market_ws", "unknown"),
            private_ws=decoded.get("private_ws", "unknown"),
            redis=decoded.get("redis_conn", "unknown"),
        )
        # Extract exchange from node_id for backward compat
        exchange = node_id.rsplit("_", 1)[0] if "_" in node_id else node_id
        return NodeStatus(
            exchange=exchange,
            node_id=node_id,
            state=decoded.get("state", "UNKNOWN"),
            mode=decoded.get("mode", "unknown"),
            connections=snap,
            heartbeat_ago_s=heartbeat_ago,
        )
    except Exception:
        return None


def list_nodes() -> list[NodeStatus]:
    """Return status for all known nodes (in-process + Redis-discovered)."""
    statuses: list[NodeStatus] = []
    redis = _redis_client

    for node_id, node in _node_registry.items():
        conn_mgr = getattr(node, "_connection_manager", None)
        snap_data = conn_mgr.snapshot() if conn_mgr else {}
        snap = ConnectionSnapshot(
            market_ws=snap_data.get("market_ws", "unknown"),
            private_ws=snap_data.get("private_ws", "unknown"),
            redis=snap_data.get("redis", "unknown"),
        )
        start_time = getattr(node, "_start_time", None)
        uptime = (time.time() - start_time) if start_time else None
        cfg = getattr(node, "_config", None)
        symbols = getattr(node, "_symbols", None) or (
            getattr(cfg, "symbols", []) if cfg is not None else []
        )
        # Extract exchange from node_id
        exchange = node_id.rsplit("_", 1)[0] if "_" in node_id else node_id
        statuses.append(NodeStatus(
            exchange=exchange,
            node_id=node_id,
            state=node.state.value,
            mode=getattr(node, "_mode", "unknown"),
            connections=snap,
            symbols=symbols,
            uptime_s=round(uptime, 1) if uptime is not None else None,
        ))

    # Also read any nodes known only via Redis
    if redis:
        try:
            known_ids = set(_node_registry.keys())
            for key in redis.scan_iter("state:*"):
                key_str = key.decode() if isinstance(key, bytes) else key
                # key format: state:{node_id} or state:{node_id}:sub_resource
                parts = key_str.split(":", 2)
                if len(parts) >= 2:
                    candidate = parts[1]
                    # Skip sub-resources (state:node_id:account, etc.)
                    if len(parts) == 2 and candidate not in known_ids:
                        ns = _redis_node_status(redis, candidate)
                        if ns:
                            statuses.append(ns)
        except Exception:
            pass

    return statuses


def get_node_or_404(exchange: str, mode: str = "live") -> Any:
    """Return in-process TradingNode or raise 404.

    Accepts exchange + mode and constructs node_id for lookup.
    Also falls back to direct exchange lookup for backward compatibility.
    """
    from ztrade.core.node_id import make_node_id
    try:
        node_id = make_node_id(exchange, mode)
    except ValueError:
        node_id = exchange

    node = _node_registry.get(node_id)
    # Fallback: try bare exchange name for backward compat
    if node is None:
        node = _node_registry.get(exchange)
    if node is None:
        raise HTTPException(status_code=404, detail=f"Node '{node_id}' not found or not running in this process")
    return node


def send_redis_command(node_id: str, command: dict) -> bool:
    """Push command to Redis cmd:{node_id} list. Returns True on success."""
    redis = _redis_client
    if redis is None:
        return False
    try:
        redis.rpush(CacheKey.cmd(node_id), json.dumps(command))
        return True
    except Exception as exc:
        import logging
        logging.getLogger(__name__).error("Redis command failed for %s: %s", node_id, exc)
        return False
