"""Runtime configuration routes — hot-reload risk parameters without restart."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator
from typing import Any

from ztrade.webapi import deps
from ztrade.infra.runtime_config import PARAM_LIMITS

router = APIRouter(prefix="/config", tags=["config"])


class ConfigOut(BaseModel):
    exchange: str
    params: dict[str, Any]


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


@router.get("/{exchange}", response_model=ConfigOut)
def get_config(exchange: str):
    """Get current runtime risk parameters for a node."""
    node = deps._node_registry.get(exchange)
    if node is None:
        raise HTTPException(status_code=404, detail=f"Node '{exchange}' not in-process")
    rt = getattr(node, "_runtime_config", None)
    if rt is None:
        raise HTTPException(status_code=503, detail="RuntimeConfig not available on this node")
    return ConfigOut(exchange=exchange, params=rt.get_all())


@router.put("/{exchange}", response_model=ConfigOut)
def update_config(exchange: str, req: ConfigUpdateRequest):
    """Batch-update runtime risk parameters. Changes take effect immediately."""
    node = deps._node_registry.get(exchange)
    if node is None:
        raise HTTPException(status_code=404, detail=f"Node '{exchange}' not in-process")
    rt = getattr(node, "_runtime_config", None)
    if rt is None:
        raise HTTPException(status_code=503, detail="RuntimeConfig not available on this node")

    rt.update(req.params)

    # Apply to RiskEngine immediately
    risk_engine = getattr(node, "_risk_engine", None)
    if risk_engine is not None:
        risk_engine.update_params()

    return ConfigOut(exchange=exchange, params=rt.get_all())


@router.put("/{exchange}/{key}", response_model=ConfigOut)
def update_config_key(exchange: str, key: str, value: float):
    """Update a single runtime parameter by key."""
    if key not in PARAM_LIMITS:
        raise HTTPException(status_code=400, detail=f"Unknown parameter '{key}'. Valid: {list(PARAM_LIMITS)}")
    lo, hi = PARAM_LIMITS[key]
    if not (lo <= value <= hi):
        raise HTTPException(
            status_code=422,
            detail=f"Value {value} out of range [{lo}, {hi}] for '{key}'",
        )

    node = deps._node_registry.get(exchange)
    if node is None:
        raise HTTPException(status_code=404, detail=f"Node '{exchange}' not in-process")
    rt = getattr(node, "_runtime_config", None)
    if rt is None:
        raise HTTPException(status_code=503, detail="RuntimeConfig not available on this node")

    rt.set(key, value)

    # Apply to RiskEngine immediately
    risk_engine = getattr(node, "_risk_engine", None)
    if risk_engine is not None:
        risk_engine.update_params()

    return ConfigOut(exchange=exchange, params=rt.get_all())


@router.delete("/{exchange}/reset", response_model=ConfigOut)
def reset_config(exchange: str):
    """Reset all runtime parameters to defaults."""
    node = deps._node_registry.get(exchange)
    if node is None:
        raise HTTPException(status_code=404, detail=f"Node '{exchange}' not in-process")
    rt = getattr(node, "_runtime_config", None)
    if rt is None:
        raise HTTPException(status_code=503, detail="RuntimeConfig not available on this node")

    rt.reset_to_defaults()

    risk_engine = getattr(node, "_risk_engine", None)
    if risk_engine is not None:
        risk_engine.update_params()

    return ConfigOut(exchange=exchange, params=rt.get_all())
