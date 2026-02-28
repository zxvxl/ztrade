"""Strategy management endpoints."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from ztrade.webapi import deps
from ztrade.webapi.response import ok, err

router = APIRouter(prefix="/strategies", tags=["strategies"])


@router.get("/{exchange}")
def list_strategies(exchange: str, mode: str = Query("live")):
    """List all registered strategies for a node."""
    node = deps.get_node_or_404(exchange, mode)
    signal_engine = getattr(node, "_signal_engine", None)
    if signal_engine is None:
        return ok(data=[])

    strategies = signal_engine.get_strategies()
    return ok(data=strategies)


@router.get("/{exchange}/{strategy_id}")
def get_strategy(
    exchange: str,
    strategy_id: str,
    mode: str = Query("live"),
):
    """Get detail for a single strategy."""
    node = deps.get_node_or_404(exchange, mode)
    signal_engine = getattr(node, "_signal_engine", None)
    if signal_engine is None:
        return err(code=503, message="SignalEngine not available")

    detail = signal_engine.get_strategy_detail(strategy_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Strategy '{strategy_id}' not found")
    return ok(data=detail)


@router.post("/{exchange}/{strategy_id}/pause")
def pause_strategy(
    exchange: str,
    strategy_id: str,
    mode: str = Query("live"),
):
    """Pause a strategy (set its paused attribute to True)."""
    node = deps.get_node_or_404(exchange, mode)
    signal_engine = getattr(node, "_signal_engine", None)
    if signal_engine is None:
        return err(code=503, message="SignalEngine not available")

    strategies = getattr(signal_engine, "_strategies", None) or {}
    strategy = strategies.get(strategy_id)
    if strategy is None:
        raise HTTPException(status_code=404, detail=f"Strategy '{strategy_id}' not found")

    strategy.paused = True
    return ok(data={"strategy_id": strategy_id, "enabled": False})


@router.post("/{exchange}/{strategy_id}/resume")
def resume_strategy(
    exchange: str,
    strategy_id: str,
    mode: str = Query("live"),
):
    """Resume a paused strategy."""
    node = deps.get_node_or_404(exchange, mode)
    signal_engine = getattr(node, "_signal_engine", None)
    if signal_engine is None:
        return err(code=503, message="SignalEngine not available")

    strategies = getattr(signal_engine, "_strategies", None) or {}
    strategy = strategies.get(strategy_id)
    if strategy is None:
        raise HTTPException(status_code=404, detail=f"Strategy '{strategy_id}' not found")

    strategy.paused = False
    return ok(data={"strategy_id": strategy_id, "enabled": True})
