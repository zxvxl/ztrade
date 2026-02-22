"""WebAPI authentication helpers."""
from __future__ import annotations

import hashlib
import hmac
import os

from fastapi import Header, HTTPException


def verify_api_key(x_api_key: str = Header(default="")) -> None:
    """FastAPI dependency — validates X-Api-Key header.

    If ZTRADE_API_KEY env var is not set, all requests pass through
    (dev-friendly default). When set, header must match exactly.
    """
    api_key = os.environ.get("ZTRADE_API_KEY", "")
    if not api_key:
        return  # no key configured → open access (dev mode)
    if not hmac.compare_digest(x_api_key, api_key):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


def verify_webhook_signature(payload: bytes, signature: str, secret: str) -> bool:
    """Verify HMAC-SHA256 webhook signature.

    Expected format: 'sha256=<hex_digest>'
    """
    expected = "sha256=" + hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
