"""OKX REST executor — implements the IExecutor interface.

Uses only Python stdlib (urllib) — no external HTTP libraries required.

Authentication:
    Sign = base64( HMAC-SHA256( timestamp + method + path + body, secret_key ) )
    Headers: OK-ACCESS-KEY, OK-ACCESS-SIGN, OK-ACCESS-TIMESTAMP, OK-ACCESS-PASSPHRASE

API docs: https://www.okx.com/docs-v5/en/
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import hmac
import json
import logging
import urllib.error
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)


class OKXExecutor:
    """Submit and cancel orders via OKX REST API v5.

    Args:
        api_key:    OKX API key.
        api_secret: OKX API secret key.
        passphrase: OKX API passphrase (set when creating the key).
        demo:       If True, use the paper-trading sandbox base URL.
    """

    BASE_URL      = "https://www.okx.com"
    BASE_URL_DEMO = "https://www.okx.com"  # same host; demo flag goes in header

    def __init__(
        self,
        api_key: str,
        api_secret: str,
        passphrase: str,
        demo: bool = False,
    ) -> None:
        self._api_key    = api_key
        self._api_secret = api_secret
        self._passphrase = passphrase
        self._demo       = demo
        self._base       = self.BASE_URL

    # ── IExecutor interface ─────────────────────────────────────────────────

    def submit_order(self, order) -> None:
        """Submit a limit order to OKX."""
        # OKX side: "buy" / "sell" (lowercase)
        side = order.side.value.lower() if hasattr(order.side, "value") else str(order.side).lower()

        body = {
            "instId":   order.instrument_id,   # e.g. "BTC-USDT"
            "tdMode":   "cross",               # cross margin (adjust if needed)
            "side":     side,
            "ordType":  "limit",
            "px":       str(order.price),
            "sz":       str(order.quantity),
            "clOrdId":  order.client_order_id,
        }
        logger.info(
            "OKX submit_order: %s %s %s @ %s (id=%s)",
            side, order.instrument_id, order.quantity, order.price, order.client_order_id,
        )
        self._signed_post("/api/v5/trade/order", body)

    def cancel_order(self, symbol: str, client_order_id: str) -> None:
        """Cancel an open order by client order ID."""
        body = {
            "instId":  symbol,
            "clOrdId": client_order_id,
        }
        logger.info("OKX cancel_order: %s on %s", client_order_id, symbol)
        self._signed_post("/api/v5/trade/cancel-order", body)

    # ── Internal helpers ────────────────────────────────────────────────────

    def _timestamp(self) -> str:
        """Return ISO-8601 UTC timestamp string required by OKX."""
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"

    def _sign(self, timestamp: str, method: str, path: str, body_str: str) -> str:
        """Compute OKX HMAC-SHA256 signature, base64-encoded."""
        message = timestamp + method.upper() + path + body_str
        digest = hmac.new(
            self._api_secret.encode("utf-8"),
            message.encode("utf-8"),
            hashlib.sha256,
        ).digest()
        return base64.b64encode(digest).decode()

    def _signed_post(self, path: str, body: dict) -> dict[str, Any]:
        """Send a signed POST request to OKX REST API."""
        body_str  = json.dumps(body)
        timestamp = self._timestamp()
        signature = self._sign(timestamp, "POST", path, body_str)

        headers = {
            "Content-Type":          "application/json",
            "OK-ACCESS-KEY":         self._api_key,
            "OK-ACCESS-SIGN":        signature,
            "OK-ACCESS-TIMESTAMP":   timestamp,
            "OK-ACCESS-PASSPHRASE":  self._passphrase,
        }
        if self._demo:
            headers["x-simulated-trading"] = "1"

        req = urllib.request.Request(
            f"{self._base}{path}",
            data=body_str.encode("utf-8"),
            method="POST",
            headers=headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                result = json.loads(resp.read())
        except urllib.error.URLError as e:
            raise RuntimeError(f"OKX network error on {path}: {e}") from e

        # OKX wraps response: {"code": "0", "data": [...]}
        code = result.get("code", "")
        if code != "0":
            msg = result.get("msg", "unknown error")
            raise RuntimeError(f"OKX API error {code}: {msg}")
        return result
