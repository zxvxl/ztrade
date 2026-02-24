"""OKX market-data WebSocket adapter.

Subscribes to OKX public WebSocket for candle1m channel.
On each closed candle, calls data_engine.on_raw_candle(CandleEvent).

OKX candle data format:
  args: {"channel": "candle1m", "instId": "BTC-USDT"}
  data: [["ts", "open", "high", "low", "close", "vol", "volCcy", "volCcyQuote", "confirm"]]
  confirm = "1" → candle is closed
"""
from __future__ import annotations

import json
import logging
import threading
import time
from decimal import Decimal
from typing import Callable, Optional

logger = logging.getLogger(__name__)

OKX_PUBLIC_WS = "wss://ws.okx.com:8443/ws/v5/business"
# Demo/paper trading endpoint (no credentials needed for market data)
OKX_PUBLIC_WS_DEMO = OKX_PUBLIC_WS

_RECONNECT_DELAY = 5  # seconds
_PING_INTERVAL   = 20  # seconds


class OKXMarketDataAdapter:
    """WebSocket adapter for OKX real-time kline (candlestick) data.

    Args:
        symbols:     List of OKX instrument IDs, e.g. ["BTC-USDT", "ETH-USDT"].
        data_engine: Must implement on_raw_candle(CandleEvent).
        demo:        If True, connect to the paper-trading WS endpoint.
        on_degraded: Optional callback(msg: str) called on WS errors.
    """
    def __init__(
        self,
        symbols: list[str],
        data_engine,
        demo: bool = False,
        connection_manager: Optional[Any] = None,
    ) -> None:
        self._symbols = symbols
        self._engine = data_engine
        self._demo = demo
        self._cm = connection_manager
        self._ws = None
        self._thread: Optional[threading.Thread] = None
        self._ping_thread: Optional[threading.Thread] = None
        self._running = False
        self._url = OKX_PUBLIC_WS_DEMO if demo else OKX_PUBLIC_WS

    # ── Public ──────────────────────────────────────────────────────────────

    def start(self) -> None:
        """Connect to OKX WebSocket and subscribe to candle channels."""
        self._running = True
        try:
            from websocket import WebSocketApp
        except ImportError:
            logger.error(
                "websocket-client not installed. Run: pip install websocket-client"
            )
            return

        self._ws = WebSocketApp(
            self._url,
            on_open=self._on_open,
            on_message=self._on_message,
            on_error=self._on_error,
            on_close=self._on_close,
        )
        self._thread = threading.Thread(
            target=self._ws.run_forever,
            name="okx-md",
            daemon=True,
        )
        self._thread.start()
        logger.info(
            "OKXMarketDataAdapter started for %s (demo=%s)", self._symbols, self._demo
        )

    def stop(self) -> None:
        """Disconnect from OKX WebSocket."""
        self._running = False
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass
        logger.info("OKXMarketDataAdapter stopped")

    # ── WS callbacks ─────────────────────────────────────────────────────────

    def _on_open(self, ws) -> None:
        """Subscribe to candle1m for each symbol after connection."""
        if self._cm:
            self._cm.on_market_ws_connected()

        args = [{"channel": "candle1m", "instId": inst_id} for inst_id in self._symbols]
        payload = json.dumps({"op": "subscribe", "args": args})
        ws.send(payload)
        logger.info("OKX subscribed to candle1m for %s", self._symbols)

        # Start keepalive ping thread
        self._ping_thread = threading.Thread(
            target=self._ping_loop, args=(ws,), name="okx-ping", daemon=True
        )
        self._ping_thread.start()

    def _on_message(self, ws, raw: str) -> None:
        logger.debug("OKX RAW: %s", raw)
        if self._cm:
            self._cm.on_market_message_received()
        if raw == "pong":
            return
        try:
            msg = json.loads(raw)
            logger.debug("OKX WS msg: %s", msg)
            # Skip subscription confirmations and pong frames
            if msg.get("event") or msg.get("data") is None:
                return
            self._process_candle_msg(msg)
        except Exception:
            logger.warning("OKX: failed to process message", exc_info=True)

    def _on_error(self, ws, error) -> None:
        logger.warning("OKX WS error: %s", error)
        if self._cm:
            self._cm.on_market_ws_disconnected()

    def _on_close(self, ws, close_status_code, close_msg) -> None:
        logger.warning("OKX WS closed (code=%s): %s", close_status_code, close_msg)
        if self._cm:
            self._cm.on_market_ws_disconnected()
        if self._running:
            logger.info("OKX: reconnecting in %ds...", _RECONNECT_DELAY)
            time.sleep(_RECONNECT_DELAY)
            self.start()

    # ── Internals ─────────────────────────────────────────────────────────────

    def _process_candle_msg(self, msg: dict) -> None:
        # Parse OKX candle message and dispatch closed candles.
        arg = msg.get("arg", {})
        inst_id = arg.get("instId", "")
        data_rows = msg.get("data", [])

        for row in data_rows:
            # row: [ts, open, high, low, close, vol, volCcy, volCcyQuote, confirm]
            if len(row) < 9:
                continue
            confirm = row[8]
            self._dispatch_candle(inst_id, row, is_closed=(confirm == "1"))

    def _dispatch_candle(self, inst_id: str, row: list, is_closed: bool = True) -> None:
        from ztrade.core.events.market import CandleEvent

        ts_ms = int(row[0])
        candle = CandleEvent(
            instrument_id=inst_id,        # e.g. "BTC-USDT"
            interval="1m",
            open=Decimal(row[1]),
            high=Decimal(row[2]),
            low=Decimal(row[3]),
            close=Decimal(row[4]),
            volume=Decimal(row[5]),
            ts_open=ts_ms,
            ts_close=ts_ms + 59_999,
            is_closed=is_closed,
        )
        self._engine.on_raw_candle(candle)

    def _ping_loop(self, ws) -> None:
        # Send OKX keepalive ping every 20 s.
        while self._running:
            time.sleep(_PING_INTERVAL)
            try:
                ws.send("ping")
            except Exception:
                break
