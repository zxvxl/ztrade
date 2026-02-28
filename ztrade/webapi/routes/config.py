"""Runtime configuration routes -- hot-reload risk parameters without restart."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, field_validator
from typing import Any

from ztrade.core.node_id import make_node_id
from ztrade.webapi import deps
from ztrade.webapi.response import ok
from ztrade.infra.runtime_config import PARAM_LIMITS

router = APIRouter(prefix="/config", tags=["config"])


class ConfigUpdateRequest(BaseModel):
    params: dict[str, float]

    @field_validator("params")
    @classmethod
    def validate_params(cls, v: dict[str, float]) -> dict[str, float]:
        errors: list[str] = []
        for key, value in v.items():
            if key not in PARAM_LIMITS:
                errors.append(f"Unknown parameter: '{key}'")
                continue
            lo, hi = PARAM_LIMITS[key]
            if not (lo <= value <= hi):
                errors.append(f"'{key}' must be between {lo} and {hi}, got {value}")
        if errors:
            raise ValueError("; ".join(errors))
        return v


@router.get("/{exchange}")
def get_config(exchange: str, mode: str = Query("live")):
    """Get current runtime risk parameters for a node."""
    node = deps.get_node_or_404(exchange, mode)
    rt = getattr(node, "_runtime_config", None)
    if rt is None:
        raise HTTPException(status_code=503, detail="RuntimeConfig not available on this node")
    return ok(data={"exchange": exchange, "mode": mode, "params": rt.get_all()})


@router.put("/{exchange}")
def update_config(exchange: str, req: ConfigUpdateRequest, mode: str = Query("live")):
    """Batch-update runtime risk parameters. Changes take effect immediately."""
    node = deps.get_node_or_404(exchange, mode)
    rt = getattr(node, "_runtime_config", None)
    if rt is None:
        raise HTTPException(status_code=503, detail="RuntimeConfig not available on this node")

    rt.update(req.params)

    # Apply to RiskEngine immediately
    risk_engine = getattr(node, "_risk_engine", None)
    if risk_engine is not None:
        risk_engine.update_params()

    return ok(data={"exchange": exchange, "mode": mode, "params": rt.get_all()})


@router.put("/{exchange}/{key}")
def update_config_key(exchange: str, key: str, value: float, mode: str = Query("live")):
    """Update a single runtime parameter by key."""
    if key not in PARAM_LIMITS:
        raise HTTPException(status_code=400, detail=f"Unknown parameter '{key}'. Valid: {list(PARAM_LIMITS)}")
    lo, hi = PARAM_LIMITS[key]
    if not (lo <= value <= hi):
        raise HTTPException(
            status_code=422,
            detail=f"Value {value} out of range [{lo}, {hi}] for '{key}'",
        )

    node = deps.get_node_or_404(exchange, mode)
    rt = getattr(node, "_runtime_config", None)
    if rt is None:
        raise HTTPException(status_code=503, detail="RuntimeConfig not available on this node")

    rt.set(key, value)

    risk_engine = getattr(node, "_risk_engine", None)
    if risk_engine is not None:
        risk_engine.update_params()

    return ok(data={"exchange": exchange, "mode": mode, "params": rt.get_all()})


@router.delete("/{exchange}/reset")
def reset_config(exchange: str, mode: str = Query("live")):
    """Reset all runtime parameters to defaults."""
    node = deps.get_node_or_404(exchange, mode)
    rt = getattr(node, "_runtime_config", None)
    if rt is None:
        raise HTTPException(status_code=503, detail="RuntimeConfig not available on this node")

    rt.reset_to_defaults()

    risk_engine = getattr(node, "_risk_engine", None)
    if risk_engine is not None:
        risk_engine.update_params()

    return ok(data={"exchange": exchange, "mode": mode, "params": rt.get_all()})
