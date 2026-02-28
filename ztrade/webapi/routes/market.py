"""Market data endpoints — candles, symbols, connection status."""

from __future__ import annotations

from fastapi import APIRouter, Query

from ztrade.webapi import deps
from ztrade.webapi.response import ok, err

router = APIRouter(prefix="/market", tags=["market"])


@router.get("/{exchange}/candles")
def get_candles(
    exchange: str,
    symbol: str = Query(..., description="e.g. BTCUSDT"),
    interval: str = Query("1m", description="1m|5m|15m|1h|4h|1d"),
    mode: str = Query("live"),
):
    """Get cached candle data from the node's L1 cache."""
    node = deps.get_node_or_404(exchange, mode)
    cache = getattr(node, "_cache", None)
    if cache is None:
        return ok(data=[])

    candles = cache.get_candles(symbol, interval)
    return ok(data=[
        {
            "ts_open": c.ts_open,
            "ts_close": getattr(c, "ts_close", None),
            "open": str(c.open),
            "high": str(c.high),
            "low": str(c.low),
            "close": str(c.close),
            "volume": str(c.volume),
        }
        for c in candles
    ])


@router.get("/{exchange}/symbols")
def list_symbols(exchange: str, mode: str = Query("live")):
    """List subscribed instrument symbols for a node."""
    node = deps.get_node_or_404(exchange, mode)
    cfg = getattr(node, "_config", None)
    symbols = getattr(node, "_symbols", None) or (
        getattr(cfg, "symbols", []) if cfg is not None else []
    )
    return ok(data=list(symbols))


@router.get("/{exchange}/status")
def market_status(exchange: str, mode: str = Query("live")):
    """Get market/private WS and Redis connection status."""
    node = deps.get_node_or_404(exchange, mode)
    conn_mgr = getattr(node, "_connection_manager", None)
    try:
        snap = conn_mgr.snapshot() if conn_mgr else {}
    except Exception:
        snap = {}
    if snap is None:
        snap = {}
    return ok(data={
        "market_ws": snap.get("market_ws", "unknown"),
        "private_ws": snap.get("private_ws", "unknown"),
        "redis": snap.get("redis", "unknown"),
    })
