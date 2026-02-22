"""AI autonomy layer REST routes."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ztrade.webapi import deps

router = APIRouter(prefix="/ai", tags=["ai"])


class ActionOut(BaseModel):
    action_id: str
    tier: int
    action_type: str
    reasoning: str
    anomaly_type: str
    status: str
    age_s: float


class AIStatus(BaseModel):
    enabled: bool
    telegram_active: bool
    llm_active: bool
    pending_count: int
    recent_decisions: list[ActionOut]


@router.get("/{exchange}/status", response_model=AIStatus)
def get_ai_status(exchange: str):
    """Get AI autonomy engine status for a node."""
    node = deps._node_registry.get(exchange)
    if node is None:
        raise HTTPException(status_code=404, detail=f"Node '{exchange}' not in-process")

    engine = getattr(node, "_ai_autonomy", None)
    if engine is None:
        return AIStatus(
            enabled=False, telegram_active=False, llm_active=False,
            pending_count=0, recent_decisions=[],
        )

    decisions = [
        ActionOut(
            action_id=a.action_id, tier=a.tier,
            action_type=a.action_type, reasoning=a.reasoning,
            anomaly_type=a.anomaly_type,
            status=a.status.value, age_s=round(a.age_s(), 1),
        )
        for a in engine.all_decisions()[-20:]
    ]

    return AIStatus(
        enabled=True,
        telegram_active=engine._bot is not None,
        llm_active=getattr(engine._analyzer, "_client", None) is not None,
        pending_count=len(engine.pending_actions()),
        recent_decisions=list(reversed(decisions)),
    )


class ApprovalRequest(BaseModel):
    approve: bool
    reason: str = ""


@router.post("/{exchange}/action/{action_id}", response_model=dict)
def resolve_action(exchange: str, action_id: str, req: ApprovalRequest):
    """Manually approve or reject a pending AI action."""
    node = deps._node_registry.get(exchange)
    if node is None:
        raise HTTPException(status_code=404, detail=f"Node '{exchange}' not in-process")

    engine = getattr(node, "_ai_autonomy", None)
    if engine is None:
        raise HTTPException(status_code=503, detail="AI engine not running")

    if req.approve:
        ok = engine._actuator.approve(action_id)
    else:
        ok = engine._actuator.reject(action_id, reason=req.reason or "api_manual")

    if not ok:
        raise HTTPException(status_code=404, detail=f"Action '{action_id}' not found or already resolved")

    return {"success": True, "action_id": action_id, "approved": req.approve}


@router.get("/{exchange}/audit", response_model=list[dict])
def get_audit_log(exchange: str, n: int = 50):
    """Return the last n AI audit log entries."""
    node = deps._node_registry.get(exchange)
    if node is None:
        raise HTTPException(status_code=404, detail=f"Node '{exchange}' not in-process")

    engine = getattr(node, "_ai_autonomy", None)
    if engine is None:
        return []

    return engine._audit.recent(n=n)
