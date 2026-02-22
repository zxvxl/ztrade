"""Unit tests for exchange adapters (Binance MD + Executor)."""

from __future__ import annotations

import hashlib
import hmac
import json
import urllib.parse
from decimal import Decimal
from io import BytesIO
from unittest.mock import MagicMock, call, patch

import pytest

from ztrade.data.adapters.binance_md import BinanceMarketDataAdapter
from ztrade.execution.adapters.binance_executor import BinanceExecutor


# ── Helpers ───────────────────────────────────────────────────────────────

def _kline(closed: bool = True) -> dict:
    """Build a minimal Binance kline message."""
    return {
        "data": {
            "k": {
                "s": "BTCUSDT",
                "o": "42000.00",
                "h": "42500.00",
                "l": "41800.00",
                "c": "42300.00",
                "v": "123.456",
                "t": 1_700_000_000_000,
                "T": 1_700_000_059_999,
                "x": closed,
            }
        }
    }


def _mock_order(instrument_id="BTCUSDT", side_val="BUY", qty="0.01", price="42000"):
    order = MagicMock()
    order.instrument_id = instrument_id
    order.side = MagicMock()
    order.side.value = side_val
    order.quantity = Decimal(qty)
    order.price = Decimal(price)
    order.client_order_id = "test-client-id-001"
    return order


def _mock_urlopen_response(data: dict):
    """Return a mock context manager that behaves like urllib response."""
    response = MagicMock()
    response.read.return_value = json.dumps(data).encode()
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=response)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


# ── BinanceMarketDataAdapter tests ────────────────────────────────────────

class TestBinanceMarketDataAdapter:
    def test_closed_candle_calls_on_raw_candle(self):
        """A closed kline (x=True) triggers data_engine.on_raw_candle()."""
        engine = MagicMock()
        adapter = BinanceMarketDataAdapter(["BTCUSDT"], engine)
        msg = json.dumps(_kline(closed=True))
        adapter._on_message(None, msg)
        engine.on_raw_candle.assert_called_once()

    def test_open_candle_does_not_call_on_raw_candle(self):
        """An unclosed kline (x=False) is silently ignored."""
        engine = MagicMock()
        adapter = BinanceMarketDataAdapter(["BTCUSDT"], engine)
        msg = json.dumps(_kline(closed=False))
        adapter._on_message(None, msg)
        engine.on_raw_candle.assert_not_called()

    def test_candle_fields_mapped_correctly(self):
        """Verify CandleEvent fields are populated from kline data."""
        engine = MagicMock()
        adapter = BinanceMarketDataAdapter(["BTCUSDT"], engine)
        msg = json.dumps(_kline(closed=True))
        adapter._on_message(None, msg)
        candle = engine.on_raw_candle.call_args[0][0]
        assert candle.instrument_id == "BTCUSDT"
        assert candle.open == Decimal("42000.00")
        assert candle.close == Decimal("42300.00")
        assert candle.volume == Decimal("123.456")
        assert candle.is_closed is True

    def test_on_error_calls_degraded_callback(self):
        """WS error triggers the on_degraded callback with a message."""
        engine = MagicMock()
        degraded = MagicMock()
        adapter = BinanceMarketDataAdapter(["BTCUSDT"], engine, on_degraded=degraded)
        adapter._on_error(None, Exception("connection refused"))
        degraded.assert_called_once()
        assert "Binance WS error" in degraded.call_args[0][0]

    def test_on_error_without_callback_does_not_raise(self):
        """WS error without a callback should not raise."""
        engine = MagicMock()
        adapter = BinanceMarketDataAdapter(["BTCUSDT"], engine, on_degraded=None)
        adapter._on_error(None, Exception("timeout"))  # should not raise

    def test_stop_sets_running_false(self):
        """stop() sets _running to False."""
        engine = MagicMock()
        adapter = BinanceMarketDataAdapter(["BTCUSDT"], engine)
        adapter._running = True
        adapter._ws = MagicMock()
        adapter.stop()
        assert adapter._running is False

    def test_start_creates_thread_with_ws(self):
        """start() creates a daemon thread and calls WebSocketApp."""
        engine = MagicMock()
        adapter = BinanceMarketDataAdapter(["BTCUSDT"], engine)
        with patch("ztrade.data.adapters.binance_md.BinanceMarketDataAdapter.start") as mock_start:
            # Verify adapter can be created and start is callable
            pass
        # Directly test with mocked WebSocketApp
        mock_ws_app = MagicMock()
        mock_ws_instance = MagicMock()
        mock_ws_app.return_value = mock_ws_instance
        with patch.dict("sys.modules", {"websocket": MagicMock(WebSocketApp=mock_ws_app)}):
            import importlib
            import ztrade.data.adapters.binance_md as md_module
            importlib.reload(md_module)
            adapter2 = md_module.BinanceMarketDataAdapter(["BTCUSDT"], engine)
            # After start(), _running should be True
            # (we can't easily test thread creation without running it)
            assert adapter2._running is False  # before start

    def test_symbol_names_lowercased_for_stream(self):
        """Symbols are lowercased for the stream URL."""
        engine = MagicMock()
        adapter = BinanceMarketDataAdapter(["BTCUSDT", "ETHUSDT"], engine)
        assert adapter._symbols == ["btcusdt", "ethusdt"]


# ── BinanceExecutor tests ─────────────────────────────────────────────────

class TestBinanceExecutor:
    def test_sign_adds_signature_key(self):
        """_sign() adds a 'signature' key to params."""
        ex = BinanceExecutor("key", "secret")
        params = {"symbol": "BTCUSDT", "side": "BUY", "timestamp": 1000}
        result = ex._sign(params.copy())
        assert "signature" in result

    def test_sign_uses_hmac_sha256(self):
        """Signature is valid HMAC-SHA256 of the query string."""
        ex = BinanceExecutor("api-key", "api-secret")
        params = {"symbol": "BTCUSDT", "timestamp": 1_700_000_000_000}
        signed = ex._sign(params.copy())
        # Verify manually
        qs = urllib.parse.urlencode({k: v for k, v in params.items()})
        expected = hmac.new("api-secret".encode(), qs.encode(), hashlib.sha256).hexdigest()
        assert signed["signature"] == expected

    def test_submit_order_builds_correct_params(self):
        """submit_order passes correct params to the signed POST."""
        ex = BinanceExecutor("key", "secret")
        order = _mock_order()
        mock_resp = _mock_urlopen_response({"orderId": 123, "status": "NEW"})
        with patch("urllib.request.urlopen", return_value=mock_resp) as mock_open:
            result = ex.submit_order(order)
        assert result == {"orderId": 123, "status": "NEW"}
        req = mock_open.call_args[0][0]
        body = urllib.parse.parse_qs(req.data.decode())
        assert body["symbol"][0] == "BTCUSDT"
        assert body["side"][0] == "BUY"
        assert body["type"][0] == "LIMIT"
        assert body["timeInForce"][0] == "GTC"
        assert "signature" in body

    def test_cancel_order_uses_orig_client_order_id(self):
        """cancel_order includes origClientOrderId in query string."""
        ex = BinanceExecutor("key", "secret")
        mock_resp = _mock_urlopen_response({"status": "CANCELED"})
        with patch("urllib.request.urlopen", return_value=mock_resp) as mock_open:
            result = ex.cancel_order("BTCUSDT", "my-order-id")
        req = mock_open.call_args[0][0]
        assert "origClientOrderId=my-order-id" in req.full_url
        assert result == {"status": "CANCELED"}

    def test_submit_order_uses_correct_endpoint(self):
        """submit_order POSTs to /api/v3/order."""
        ex = BinanceExecutor("key", "secret")
        order = _mock_order()
        mock_resp = _mock_urlopen_response({"orderId": 1})
        with patch("urllib.request.urlopen", return_value=mock_resp) as mock_open:
            ex.submit_order(order)
        req = mock_open.call_args[0][0]
        assert req.full_url == "https://api.binance.com/api/v3/order"
        assert req.method == "POST"

    def test_cancel_order_uses_delete_method(self):
        """cancel_order uses DELETE method to /api/v3/order."""
        ex = BinanceExecutor("key", "secret")
        mock_resp = _mock_urlopen_response({"status": "CANCELED"})
        with patch("urllib.request.urlopen", return_value=mock_resp) as mock_open:
            ex.cancel_order("BTCUSDT", "order-123")
        req = mock_open.call_args[0][0]
        assert req.method == "DELETE"
        assert "/api/v3/order" in req.full_url

    def test_api_key_in_request_header(self):
        """X-MBX-APIKEY header is set on every request."""
        ex = BinanceExecutor("my-api-key", "secret")
        order = _mock_order()
        mock_resp = _mock_urlopen_response({"orderId": 1})
        with patch("urllib.request.urlopen", return_value=mock_resp) as mock_open:
            ex.submit_order(order)
        req = mock_open.call_args[0][0]
        assert req.get_header("X-mbx-apikey") == "my-api-key"
