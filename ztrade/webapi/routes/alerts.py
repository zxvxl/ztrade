"""Alert endpoints — list, get, acknowledge, dismiss."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from ztrade.infra.decision_store import DecisionStore
from ztrade.webapi.response import ok, ok_list, err

router = APIRouter(prefix="/alerts", tags=["alerts"])

# Global DecisionStore instance (initialized at app startup)
_decision_store: Optional[DecisionStore] = None


def init_decision_store(store: DecisionStore) -> None:
    """Set the DecisionStore used by alert endpoints."""
    global _decision_store
    _decision_store = store


def _get_store() -> DecisionStore:
    if _decision_store is None:
        raise HTTPException(status_code=503, detail="DecisionStore not initialized")
    return _decision_store


@router.get("")
def list_alerts(
    node_id: Optional[str] = Query(None),
    alert_type: Optional[str] = Query(None, alias="type"),
    severity: Optional[str] = Query(None),
    status: Optional[str] = Query(None, description="active|acknowledged|dismissed"),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    """Query alert history with optional filters."""
    store = _get_store()
    alerts = store.list_alerts(
        node_id=node_id,
        alert_type=alert_type,
        severity=severity,
        status=status,
        limit=limit,
        offset=offset,
    )
    return ok_list(items=alerts, total=len(alerts), limit=limit, offset=offset)


@router.get("/{alert_id}")
def get_alert(alert_id: str):
    """Get a single alert by ID."""
    store = _get_store()
    # list_alerts doesn't support single-id lookup; filter manually
    alerts = store.list_alerts(limit=1, offset=0)
    # Use a direct SQL query via the store's connection for exact match
    cursor = store._conn.execute(
        "SELECT alert_id, timestamp_ms, node_id, alert_type, severity, status, message "
        "FROM alert_history WHERE alert_id = ?",
        (alert_id,),
    )
    row = cursor.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Alert '{alert_id}' not found")
    return ok(data={
        "alert_id": row[0],
        "timestamp_ms": row[1],
        "node_id": row[2],
        "alert_type": row[3],
        "severity": row[4],
        "status": row[5],
        "message": row[6],
    })


@router.post("/{alert_id}/ack")
def ack_alert(alert_id: str):
    """Acknowledge an alert (set status to 'acknowledged')."""
    store = _get_store()
    updated = store.update_alert_status(alert_id, "acknowledged")
    if not updated:
        raise HTTPException(status_code=404, detail=f"Alert '{alert_id}' not found")
    return ok(data={"alert_id": alert_id, "status": "acknowledged"})


@router.post("/{alert_id}/dismiss")
def dismiss_alert(alert_id: str):
    """Dismiss an alert (set status to 'dismissed')."""
    store = _get_store()
    updated = store.update_alert_status(alert_id, "dismissed")
    if not updated:
        raise HTTPException(status_code=404, detail=f"Alert '{alert_id}' not found")
    return ok(data={"alert_id": alert_id, "status": "dismissed"})
