"""Risk status route."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from ztrade.core.node_id import make_node_id
from ztrade.webapi import deps
from ztrade.webapi.response import ok

router = APIRouter(prefix="/risk", tags=["risk"])

_RULE_NAMES = {
    "R1": "日亏损限制 (-5%)",
    "R2": "单笔风险 (2%)",
    "R3": "单品种敞口 (30%)",
    "R4": "品种日亏 (-3%)",
    "R5": "总保证金占用 (80%)",
    "R6": "同向敞口 (50%)",
    "R7": "最大杠杆 (10x)",
    "R8": "爆仓距离预警 (20%)",
}

_RULE_PHASES = {
    "R1": 1, "R2": 2, "R3": 2, "R4": 2,
    "R5": 3, "R6": 3, "R7": 3, "R8": 4,
}


class EmergencyRequest(BaseModel):
    reason: str


class ResumeRequest(BaseModel):
    reason: str
    confirm: str


@router.get("/{exchange}")
def get_risk_status(exchange: str, mode: str = Query("live")):
    """Get current risk engine state and rule statuses."""
    node = deps.get_node_or_404(exchange, mode)

    risk_engine = getattr(node, "_risk_engine", None)
    cache = getattr(node, "_cache", None)

    # Try to use get_daily_stats() for comprehensive data
    daily_stats: dict = {}
    if risk_engine and hasattr(risk_engine, "get_daily_stats"):
        try:
            result = risk_engine.get_daily_stats()
            if isinstance(result, dict):
                daily_stats = result
        except Exception:
            pass

    # Engine state
    engine_state = daily_stats.get("state", "UNKNOWN")
    if not engine_state or engine_state == "UNKNOWN":
        if risk_engine:
            state = getattr(risk_engine, "_state", None)
            engine_state = state.value if hasattr(state, "value") else str(state)

    halted_since_ms = daily_stats.get("halted_since_ms")

    # Daily PnL
    daily_pnl_pct = 0.0
    margin_pct = 0.0
    if daily_stats:
        try:
            daily_pnl_pct = float(daily_stats.get("daily_pnl_pct", 0))
        except (ValueError, TypeError):
            pass
        try:
            margin_pct = float(daily_stats.get("margin_usage_pct", 0))
        except (ValueError, TypeError):
            pass
    elif cache:
        account = cache.get_account()
        if account:
            balance = float(account.get("balance", 0))
            pnl = float(account.get("daily_pnl", 0))
            margin = float(account.get("used_margin", 0))
            if balance > 0:
                daily_pnl_pct = pnl / balance * 100
                margin_pct = margin / balance * 100

    # Get rule usage percentages
    usage_pct: dict = {}
    if risk_engine and hasattr(risk_engine, "get_rule_usage_pct"):
        try:
            result = risk_engine.get_rule_usage_pct()
            if isinstance(result, dict):
                usage_pct = result
        except Exception:
            pass

    # Build rule statuses
    rules = []
    for rule_id, name in _RULE_NAMES.items():
        pct = usage_pct.get(rule_id)
        if pct is not None and isinstance(pct, (int, float)):
            pct_display = round(pct * 100, 1)
            status = "FAIL" if pct >= 1.0 else ("WARN" if pct >= 0.7 else "PASS")
        elif rule_id == "R8":
            pct_display = None
            status = "N/A"
        else:
            pct_display = 0.0
            status = "PASS"

        rules.append({
            "rule_id": rule_id,
            "name": name,
            "phase": _RULE_PHASES.get(rule_id, 0),
            "status": status,
            "usage_pct": pct_display,
        })

    return ok(data={
        "engine_state": engine_state,
        "halted_since_ms": halted_since_ms,
        "rules": rules,
        "daily_pnl_pct": round(daily_pnl_pct * 100, 2) if abs(daily_pnl_pct) < 1 else round(daily_pnl_pct, 2),
        "margin_usage_pct": round(margin_pct * 100, 2) if abs(margin_pct) < 1 else round(margin_pct, 2),
    })


@router.post("/{exchange}/emergency")
def emergency_stop(exchange: str, mode: str = Query("live"), req: EmergencyRequest = ...):
    """Emergency stop. Sends PAUSE command and closes all positions."""
    node_id = make_node_id(exchange, mode)
    node = deps.get_node_or_404(exchange, mode)

    payload = {
        "type": "PAUSE",
        "request_id": str(uuid.uuid4()),
        "reason": req.reason,
    }

    # Try in-process
    cmd_handler = getattr(node, "_command_handler", None)
    if cmd_handler:
        cmd_handler.inject(payload)
        cmd_handler.poll()
        return ok(data={"accepted": True, "message": "Emergency stop initiated"})

    # Fallback: Redis
    if deps.send_redis_command(node_id, payload):
        return ok(data={"accepted": True, "message": "Emergency stop queued via Redis"})

    raise HTTPException(status_code=503, detail=f"Node '{node_id}' not reachable")


@router.post("/{exchange}/resume")
def resume_from_halt(exchange: str, mode: str = Query("live"), req: ResumeRequest = ...):
    """Resume from HALTED state. Requires double confirmation."""
    if req.confirm != "CONFIRM":
        raise HTTPException(status_code=400, detail="Must confirm with 'CONFIRM' string")

    node_id = make_node_id(exchange, mode)
    node = deps.get_node_or_404(exchange, mode)

    payload = {
        "type": "RESUME",
        "request_id": str(uuid.uuid4()),
        "reason": req.reason,
    }

    cmd_handler = getattr(node, "_command_handler", None)
    if cmd_handler:
        cmd_handler.inject(payload)
        cmd_handler.poll()
        return ok(data={"accepted": True, "message": "Resume command sent"})

    if deps.send_redis_command(node_id, payload):
        return ok(data={"accepted": True, "message": "Resume command queued via Redis"})

    raise HTTPException(status_code=503, detail=f"Node '{node_id}' not reachable")
