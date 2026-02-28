"""Audit log query endpoint."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query

from ztrade.infra.audit_logger import AuditLogger
from ztrade.webapi.response import ok_list

router = APIRouter(prefix="/audit", tags=["audit"])

# Global AuditLogger instance (initialized at app startup)
_audit_logger: Optional[AuditLogger] = None


def init_audit_logger(logger: AuditLogger) -> None:
    """Set the AuditLogger used by audit endpoints."""
    global _audit_logger
    _audit_logger = logger


@router.get("")
def list_audit_entries(limit: int = Query(100, ge=1, le=1000), offset: int = Query(0, ge=0)):
    """Query recent audit log entries from the JSONL file."""
    if _audit_logger is None:
        return ok_list(items=[], total=0, limit=limit, offset=offset)

    try:
        entries = _audit_logger.read_recent(limit=limit)
    except Exception:
        entries = []
    return ok_list(items=entries, total=len(entries), limit=limit, offset=offset)
