"""Binance REST executor — implements the IExecutor interface.

Uses only Python stdlib (urllib) -- no external HTTP libraries required.
Only used in live mode; paper mode uses PaperExecutor.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
import urllib.parse
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)


class BinanceExecutor:
    """Submit and cancel orders via Binance REST API."""

    BASE_URL = "https://api.binance.com"

    def __init__(self, api_key: str, api_secret: str) -> None:
        self._api_key = api_key
        self._api_secret = api_secret

    def submit_order(self, order) -> dict[str, Any]:
        """Submit a limit order to Binance. Returns the exchange response dict."""
        side = order.side.value.upper() if hasattr(order.side, "value") else str(order.side).upper()
        params = {
            "symbol": order.instrument_id,
            "side": side,
            "type": "LIMIT",
            "timeInForce": "GTC",
            "quantity": str(order.quantity),
            "price": str(order.price),
            "newClientOrderId": order.client_order_id,
            "timestamp": int(time.time() * 1000),
        }
        logger.info("Submitting order %s: %s %s %s @ %s",
                    order.client_order_id, side, order.instrument_id, order.quantity, order.price)
        return self._signed_post("/api/v3/order", params)

    def cancel_order(self, symbol: str, client_order_id: str) -> dict[str, Any]:
        """Cancel an open order by client_order_id."""
        params = {
            "symbol": symbol,
            "origClientOrderId": client_order_id,
            "timestamp": int(time.time() * 1000),
        }
        logger.info("Cancelling order %s on %s", client_order_id, symbol)
        return self._signed_delete("/api/v3/order", params)

    # ---- Internal helpers --------------------------------------------------

    def _sign(self, params: dict) -> dict:
        query_string = urllib.parse.urlencode(params)
        signature = hmac.new(
            self._api_secret.encode("utf-8"),
            query_string.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        params["signature"] = signature
        return params

    def _signed_post(self, path: str, params: dict) -> dict[str, Any]:
        params = self._sign(params)
        body = urllib.parse.urlencode(params).encode("utf-8")
        req = urllib.request.Request(
            f"{self.BASE_URL}{path}",
            data=body,
            method="POST",
            headers={
                "X-MBX-APIKEY": self._api_key,
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read())

    def _signed_delete(self, path: str, params: dict) -> dict[str, Any]:
        params = self._sign(params)
        query_string = urllib.parse.urlencode(params)
        req = urllib.request.Request(
            f"{self.BASE_URL}{path}?{query_string}",
            method="DELETE",
            headers={"X-MBX-APIKEY": self._api_key},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read())
