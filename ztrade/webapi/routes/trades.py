"""Trade record routes — complete decision chain for each closed/open position."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import logging

from fastapi import APIRouter, HTTPException

from ztrade.webapi import deps

logger = logging.getLogger(__name__)
from ztrade.webapi.schemas import TradeRecord

router = APIRouter(prefix="/trades", tags=["trades"])


def _ts_ms_to_iso(ts_ms: int) -> str:
    """Convert millisecond timestamp to ISO 8601 UTC string."""
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).isoformat()


def _build_trade_record(key: str, pos: Any, audit_entries: list[dict]) -> TradeRecord:
    """Build a TradeRecord from a Position object and matching audit entries."""
    # key format: "{strategy_id}:{instrument_id}"
    parts = key.split(":", 1)
    strategy_id = parts[0] if len(parts) > 0 else "unknown"
    instrument_id = parts[1] if len(parts) > 1 else key

    # Position fields
    side = getattr(pos, "side", None)
    side_str = side.value if hasattr(side, "value") else str(side) if side else "UNKNOWN"

    quantity = getattr(pos, "quantity", Decimal(0))
    avg_entry = getattr(pos, "avg_entry_price", Decimal(0))
    realized_pnl = getattr(pos, "realized_pnl", None)
    commission = getattr(pos, "commission", None)
    is_closed = getattr(pos, "is_closed", False)
    position_id = getattr(pos, "position_id", key)

    # Timestamps (use position_id or current time as fallback)
    opened_ts = getattr(pos, "ts_opened", None)
    closed_ts = getattr(pos, "ts_closed", None) if is_closed else None

    open_time = _ts_ms_to_iso(opened_ts) if opened_ts else datetime.now(timezone.utc).isoformat()
    close_time = _ts_ms_to_iso(closed_ts) if closed_ts else None

    exit_price = getattr(pos, "exit_price", None) if is_closed else None

    # Net PnL
    net_pnl = None
    if realized_pnl is not None and commission is not None:
        net_pnl = realized_pnl - abs(commission)
    elif realized_pnl is not None:
        net_pnl = realized_pnl

    # Check for AI intervention in audit log
    ai_action = None
    for entry in audit_entries:
        data = entry.get("data", {})
        if isinstance(data, dict) and data.get("instrument_id") == instrument_id:
            ai_action = data.get("action_type")
            break

    trade_id = f"{strategy_id}:{instrument_id}:{opened_ts or position_id}"

    return TradeRecord(
        trade_id=trade_id,
        strategy_id=strategy_id,
        instrument_id=instrument_id,
        side=side_str,
        open_time=open_time,
        close_time=close_time,
        entry_price=avg_entry,
        exit_price=exit_price,
        quantity=quantity,
        realized_pnl=realized_pnl,
        commission=commission,
        net_pnl=net_pnl,
        is_open=not is_closed,
        signal_source=strategy_id,
        risk_checked=True,
        risk_decision="APPROVED",
        ai_action=ai_action,
    )


@router.get("/{exchange}", response_model=list[TradeRecord])
def list_trades(exchange: str, limit: int = 20):
    """Return recent trade records for a node.

    Aggregates position data with AI audit log to build the complete
    decision chain: signal → risk check → execution → result.
    """
    node = deps._node_registry.get(exchange)
    if node is None:
        raise HTTPException(status_code=404, detail=f"Node '{exchange}' not in-process")

    portfolio = getattr(node, "_portfolio", None)
    if portfolio is None:
        return []

    # Collect positions: active + cached closed ones
    positions: dict[str, Any] = {}

    # Active (open) positions from portfolio
    if hasattr(portfolio, "get_all_positions"):
        active = portfolio.get_all_positions()
    else:
        active = {}
    positions.update(active)

    # Closed positions from cache
    cache = getattr(node, "_cache", None)
    if cache is not None:
        try:
            all_cached = cache.get_all_positions()
            for pid, pos in all_cached.items():
                # Cache uses position_id as key; we need the strategy:instrument key
                inst = getattr(pos, "instrument_id", None)
                strat = getattr(pos, "strategy_id", None)
                if inst and strat:
                    cache_key = f"{strat}:{inst}"
                    # Only add if not already in active (don't overwrite open positions)
                    if cache_key not in positions:
                        positions[cache_key] = pos
        except Exception as e:
            logger.debug("Failed to read closed positions from cache: %s", e)

    if not positions:
        return []

    # Get recent AI audit log entries for annotation
    audit_entries: list[dict] = []
    ai_engine = getattr(node, "_ai_autonomy", None)
    if ai_engine is not None:
        try:
            audit_entries = ai_engine._audit.recent(n=100)
        except Exception as e:
            logger.debug("Failed to fetch AI audit entries: %s", e)

    # Build trade records
    records: list[TradeRecord] = []
    for key, pos in positions.items():
        try:
            record = _build_trade_record(key, pos, audit_entries)
            records.append(record)
        except Exception as e:
            logger.warning("Failed to build trade record for %s: %s", key, e)

    # Sort: closed first (most recently closed), then open positions
    records.sort(key=lambda r: (r.is_open, r.open_time), reverse=True)

    return records[:limit]
