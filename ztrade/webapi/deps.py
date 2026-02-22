"""FastAPI dependency injection — NodeRegistry and Redis."""

from __future__ import annotations

import json
import time
from typing import Any, Optional

from fastapi import HTTPException

from ztrade.webapi.schemas import ConnectionSnapshot, NodeStatus

# ---------------------------------------------------------------------------
# Global singletons (populated at app startup)
# ---------------------------------------------------------------------------

_redis_client: Optional[Any] = None
_node_registry: dict[str, Any] = {}   # exchange -> TradingNode instance


def configure(redis_client: Optional[Any] = None, nodes: Optional[dict] = None) -> None:
    """Inject dependencies at startup."""
    global _redis_client, _node_registry
    if redis_client is not None:
        _redis_client = redis_client
    if nodes:
        _node_registry.update(nodes)


def register_node(exchange: str, node: Any) -> None:
    _node_registry[exchange] = node


def unregister_node(exchange: str) -> None:
    _node_registry.pop(exchange, None)


# ---------------------------------------------------------------------------
# FastAPI dependency functions
# ---------------------------------------------------------------------------

def get_redis() -> Optional[Any]:
    return _redis_client


def get_registry() -> dict[str, Any]:
    return _node_registry


# ---------------------------------------------------------------------------
# State helpers
# ---------------------------------------------------------------------------

def _redis_node_status(redis, exchange: str) -> Optional[NodeStatus]:
    """Read node state from Redis hash state:{exchange}."""
    try:
        key = f"state:{exchange}"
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
        return NodeStatus(
            exchange=exchange,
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

    for exchange, node in _node_registry.items():
        conn_mgr = getattr(node, "_connection_manager", None)
        snap_data = conn_mgr.snapshot() if conn_mgr else {}
        snap = ConnectionSnapshot(
            market_ws=snap_data.get("market_ws", "unknown"),
            private_ws=snap_data.get("private_ws", "unknown"),
            redis=snap_data.get("redis", "unknown"),
        )
        start_time = getattr(node, "_start_time", None)
        uptime = (time.time() - start_time) if start_time else None
        symbols = getattr(node, "_symbols", None) or (
            getattr(node, "_config", {}).get("symbols", []) if hasattr(node, "_config") else []
        )
        statuses.append(NodeStatus(
            exchange=exchange,
            state=node.state.value,
            mode=getattr(node, "_mode", "unknown"),
            connections=snap,
            symbols=symbols,
            uptime_s=round(uptime, 1) if uptime is not None else None,
        ))

    # Also read any nodes known only via Redis
    if redis:
        try:
            known = {s.exchange for s in statuses}
            for key in redis.scan_iter("state:*"):
                key_str = key.decode() if isinstance(key, bytes) else key
                exch = key_str.split(":", 1)[1]
                if ":" not in exch and exch not in known:
                    ns = _redis_node_status(redis, exch)
                    if ns:
                        statuses.append(ns)
        except Exception:
            pass

    return statuses


def get_node_or_404(exchange: str) -> Any:
    """Return in-process TradingNode or raise 404."""
    node = _node_registry.get(exchange)
    if node is None:
        raise HTTPException(status_code=404, detail=f"Node '{exchange}' not found or not running in this process")
    return node


def send_redis_command(exchange: str, command: dict) -> bool:
    """Push command to Redis cmd:{exchange} list. Returns True on success."""
    redis = _redis_client
    if redis is None:
        return False
    try:
        import json
        redis.rpush(f"cmd:{exchange}", json.dumps(command))
        return True
    except Exception:
        return False
