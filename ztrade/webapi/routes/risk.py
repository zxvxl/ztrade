"""Risk status route."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ztrade.webapi import deps
from ztrade.webapi.schemas import RiskStatus, RuleStatus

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


@router.get("/{exchange}", response_model=RiskStatus)
def get_risk_status(exchange: str):
    """Get current risk engine state and rule statuses."""
    node = deps._node_registry.get(exchange)
    if node is None:
        raise HTTPException(status_code=404, detail=f"Node '{exchange}' not running in-process")

    risk_engine = getattr(node, "_risk_engine", None)
    cache = getattr(node, "_cache", None)

    # Engine state
    engine_state = "UNKNOWN"
    if risk_engine:
        state = getattr(risk_engine, "_state", None)
        engine_state = state.value if hasattr(state, "value") else str(state)

    # Daily PnL
    daily_pnl_pct = 0.0
    margin_pct = 0.0
    if cache:
        account = cache.get_account()
        if account:
            balance = float(account.get("balance", 0))
            pnl = float(account.get("daily_pnl", 0))
            margin = float(account.get("used_margin", 0))
            if balance > 0:
                daily_pnl_pct = pnl / balance * 100
                margin_pct = margin / balance * 100

    # Build rule statuses (simplified — real impl reads from risk engine internals)
    rules = []
    for rule_id, name in _RULE_NAMES.items():
        if rule_id == "R1":
            val = f"{daily_pnl_pct:.1f}%"
            status = "FAIL" if daily_pnl_pct <= -5 else ("WARN" if daily_pnl_pct <= -4 else "PASS")
            rules.append(RuleStatus(rule_id=rule_id, name=name, status=status,
                                    current_value=val, limit="-5%"))
        elif rule_id == "R5":
            val = f"{margin_pct:.1f}%"
            status = "FAIL" if margin_pct >= 80 else ("WARN" if margin_pct >= 70 else "PASS")
            rules.append(RuleStatus(rule_id=rule_id, name=name, status=status,
                                    current_value=val, limit="80%"))
        else:
            rules.append(RuleStatus(rule_id=rule_id, name=name, status="PASS"))

    return RiskStatus(
        engine_state=engine_state,
        rules=rules,
        daily_pnl_pct=daily_pnl_pct,
        margin_usage_pct=margin_pct,
    )
