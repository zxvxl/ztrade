"""Unit tests for OKX exchange adapters."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest

from ztrade.data.adapters.okx_md import OKXMarketDataAdapter
from ztrade.execution.adapters.okx_executor import OKXExecutor


# ── Helpers ───────────────────────────────────────────────────────────────

def _candle_msg(closed: bool = True, inst_id: str = "BTC-USDT") -> str:
    """Build a minimal OKX candle WebSocket message."""
    confirm = "1" if closed else "0"
    return json.dumps({
        "arg": {"channel": "candle1m", "instId": inst_id},
        "data": [
            ["1700000000000", "42000", "42500", "41800", "42300",
             "123.456", "5200000", "5200000", confirm],
        ],
    })


def _mock_order(inst_id="BTC-USDT", side_val="BUY", qty="0.01", price="42000"):
    order = MagicMock()
    order.instrument_id = inst_id
    order.side = MagicMock()
    order.side.value = side_val
    order.quantity = Decimal(qty)
    order.price = Decimal(price)
    order.client_order_id = "test-cl-ord-001"
    return order


def _mock_urlopen_response(data: dict):
    response = MagicMock()
    response.read.return_value = json.dumps(data).encode()
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=response)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


# ── OKXMarketDataAdapter ──────────────────────────────────────────────────

class TestOKXMarketDataAdapter:
    def test_closed_candle_fires_on_raw_candle(self):
        """confirm='1' → on_raw_candle called."""
        engine = MagicMock()
        adapter = OKXMarketDataAdapter(["BTC-USDT"], engine)
        adapter._on_message(None, _candle_msg(closed=True))
        engine.on_raw_candle.assert_called_once()

    def test_open_candle_dispatched_through(self):
        """confirm='0' → on_raw_candle IS called (DataEngine filters open candles)."""
        engine = MagicMock()
        adapter = OKXMarketDataAdapter(["BTC-USDT"], engine)
        adapter._on_message(None, _candle_msg(closed=False))
        engine.on_raw_candle.assert_called_once()
        candle = engine.on_raw_candle.call_args[0][0]
        assert candle.is_closed is False

    def test_candle_fields_correct(self):
        """Verify CandleEvent fields are mapped from OKX row."""
        engine = MagicMock()
        adapter = OKXMarketDataAdapter(["BTC-USDT"], engine)
        adapter._on_message(None, _candle_msg(closed=True))
        candle = engine.on_raw_candle.call_args[0][0]
        assert candle.instrument_id == "BTC-USDT"
        assert candle.open  == Decimal("42000")
        assert candle.close == Decimal("42300")
        assert candle.volume == Decimal("123.456")
        assert candle.is_closed is True

    def test_subscription_event_skipped(self):
        """Subscribe confirmation ('event' key) is silently ignored."""
        engine = MagicMock()
        adapter = OKXMarketDataAdapter(["BTC-USDT"], engine)
        msg = json.dumps({"event": "subscribe", "arg": {"channel": "candle1m"}})
        adapter._on_message(None, msg)
        engine.on_raw_candle.assert_not_called()

    def test_on_error_calls_connection_manager(self):
        """WS error triggers connection_manager.on_market_ws_disconnected()."""
        engine = MagicMock()
        cm = MagicMock()
        adapter = OKXMarketDataAdapter(["BTC-USDT"], engine, connection_manager=cm)
        adapter._on_error(None, Exception("timeout"))
        cm.on_market_ws_disconnected.assert_called_once()

    def test_stop_sets_running_false(self):
        engine = MagicMock()
        adapter = OKXMarketDataAdapter(["BTC-USDT"], engine)
        adapter._running = True
        adapter._ws = MagicMock()
        adapter.stop()
        assert adapter._running is False

    def test_demo_flag_uses_demo_url(self):
        """demo=True → _url is the paper-trading endpoint."""
        from ztrade.data.adapters.okx_md import OKX_PUBLIC_WS_DEMO
        engine = MagicMock()
        adapter = OKXMarketDataAdapter(["BTC-USDT"], engine, demo=True)
        assert adapter._url == OKX_PUBLIC_WS_DEMO

    def test_live_flag_uses_live_url(self):
        """demo=False (default) → _url is the live endpoint."""
        from ztrade.data.adapters.okx_md import OKX_PUBLIC_WS
        engine = MagicMock()
        adapter = OKXMarketDataAdapter(["BTC-USDT"], engine, demo=False)
        assert adapter._url == OKX_PUBLIC_WS


# ── OKXExecutor ───────────────────────────────────────────────────────────

class TestOKXExecutor:
    def test_sign_returns_base64_string(self):
        """_sign() returns a non-empty base64 string."""
        ex = OKXExecutor("key", "secret", "pass")
        sig = ex._sign("2024-01-01T00:00:00.000Z", "POST", "/api/v5/trade/order", "{}")
        assert len(sig) > 0
        # Valid base64
        base64.b64decode(sig)

    def test_sign_correct_hmac(self):
        """Signature matches manual HMAC-SHA256 computation."""
        ex = OKXExecutor("key", "my-secret", "pass")
        ts, method, path, body = "2024-01-01T00:00:00.000Z", "POST", "/api/v5/trade/order", '{"instId":"BTC-USDT"}'
        expected_msg = ts + method + path + body
        expected_sig = base64.b64encode(
            hmac.new("my-secret".encode(), expected_msg.encode(), hashlib.sha256).digest()
        ).decode()
        assert ex._sign(ts, method, path, body) == expected_sig

    def test_submit_order_posts_to_correct_endpoint(self):
        """submit_order hits /api/v5/trade/order."""
        ex = OKXExecutor("key", "secret", "pass")
        order = _mock_order()
        mock_resp = _mock_urlopen_response({"code": "0", "data": [{"ordId": "123"}]})
        with patch("urllib.request.urlopen", return_value=mock_resp) as mock_open:
            ex.submit_order(order)
        req = mock_open.call_args[0][0]
        assert "/api/v5/trade/order" in req.full_url
        assert req.method == "POST"

    def test_submit_order_body_contains_fields(self):
        """Request body contains instId, side, ordType, px, sz, clOrdId."""
        ex = OKXExecutor("key", "secret", "pass")
        order = _mock_order()
        mock_resp = _mock_urlopen_response({"code": "0", "data": []})
        with patch("urllib.request.urlopen", return_value=mock_resp) as mock_open:
            ex.submit_order(order)
        req = mock_open.call_args[0][0]
        body = json.loads(req.data.decode())
        assert body["instId"]  == "BTC-USDT"
        assert body["side"]    == "buy"
        assert body["ordType"] == "limit"
        assert body["px"]      == "42000"
        assert body["sz"]      == "0.01"
        assert body["clOrdId"] == "test-cl-ord-001"

    def test_cancel_order_posts_to_correct_endpoint(self):
        """cancel_order hits /api/v5/trade/cancel-order."""
        ex = OKXExecutor("key", "secret", "pass")
        mock_resp = _mock_urlopen_response({"code": "0", "data": []})
        with patch("urllib.request.urlopen", return_value=mock_resp) as mock_open:
            ex.cancel_order("BTC-USDT", "my-order-id")
        req = mock_open.call_args[0][0]
        assert "/api/v5/trade/cancel-order" in req.full_url

    def test_cancel_order_body_has_client_order_id(self):
        """cancel_order body contains instId and clOrdId."""
        ex = OKXExecutor("key", "secret", "pass")
        mock_resp = _mock_urlopen_response({"code": "0", "data": []})
        with patch("urllib.request.urlopen", return_value=mock_resp) as mock_open:
            ex.cancel_order("BTC-USDT", "cancel-me")
        req = mock_open.call_args[0][0]
        body = json.loads(req.data.decode())
        assert body["instId"]  == "BTC-USDT"
        assert body["clOrdId"] == "cancel-me"

    def test_auth_headers_present(self):
        """Request includes all four OKX auth headers."""
        ex = OKXExecutor("my-key", "secret", "my-pass")
        order = _mock_order()
        mock_resp = _mock_urlopen_response({"code": "0", "data": []})
        with patch("urllib.request.urlopen", return_value=mock_resp) as mock_open:
            ex.submit_order(order)
        req = mock_open.call_args[0][0]
        # Headers are stored lowercase in urllib.request.Request
        headers = {k.lower(): v for k, v in req.headers.items()}
        assert headers.get("ok-access-key") == "my-key"
        assert headers.get("ok-access-passphrase") == "my-pass"
        assert "ok-access-sign" in headers
        assert "ok-access-timestamp" in headers

    def test_demo_mode_adds_simulated_header(self):
        """demo=True adds x-simulated-trading: 1 header."""
        ex = OKXExecutor("key", "secret", "pass", demo=True)
        order = _mock_order()
        mock_resp = _mock_urlopen_response({"code": "0", "data": []})
        with patch("urllib.request.urlopen", return_value=mock_resp) as mock_open:
            ex.submit_order(order)
        req = mock_open.call_args[0][0]
        headers = {k.lower(): v for k, v in req.headers.items()}
        assert headers.get("x-simulated-trading") == "1"
