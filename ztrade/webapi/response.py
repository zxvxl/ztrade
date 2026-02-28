"""ztrade/webapi/response.py -- Unified API response wrappers."""

from __future__ import annotations

from typing import Any, Optional


def ok(data: Any = None, message: str = "success") -> dict:
    """Quick success response."""
    return {"code": 0, "message": message, "data": data}


def ok_list(items: list, total: int, limit: int, offset: int) -> dict:
    """Quick paginated response."""
    return {
        "code": 0,
        "message": "success",
        "data": {
            "total": total,
            "items": items,
            "limit": limit,
            "offset": offset,
        },
    }


def err(code: int, message: str) -> dict:
    """Quick error response."""
    return {"code": code, "message": message, "data": None}
