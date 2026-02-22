"""Binance market-data WebSocket adapter.

Subscribes to Binance combined-stream kline@1m for given symbols.
On each closed candle, calls data_engine.on_raw_candle(CandleEvent).
"""
from __future__ import annotations

import json
import logging
import threading
import time
from decimal import Decimal
from typing import Callable, Optional

logger = logging.getLogger(__name__)

BINANCE_WS_URL = "wss://stream.binance.com:9443/stream"


class BinanceMarketDataAdapter:
    """WebSocket adapter for Binance real-time kline data."""

    def __init__(
        self,
        symbols: list[str],
        data_engine,
        on_degraded: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._symbols = [s.lower() for s in symbols]
        self._engine = data_engine
        self._on_degraded = on_degraded
        self._ws = None
        self._thread: Optional[threading.Thread] = None
        self._running = False

    def start(self) -> None:
        """Connect to Binance WebSocket and start receiving klines."""
        self._running = True
        streams = "/".join(f"{s}@kline_1m" for s in self._symbols)
        url = f"{BINANCE_WS_URL}?streams={streams}"
        try:
            from websocket import WebSocketApp
        except ImportError:
            logger.error("websocket-client not installed. Run: pip install websocket-client")
            return

        self._ws = WebSocketApp(
            url,
            on_message=self._on_message,
            on_error=self._on_error,
            on_close=self._on_close,
        )
        self._thread = threading.Thread(
            target=self._ws.run_forever,
            kwargs={"ping_interval": 20},
            name="binance-md",
            daemon=True,
        )
        self._thread.start()
        logger.info("BinanceMarketDataAdapter started for %s", self._symbols)

    def stop(self) -> None:
        """Stop the WebSocket connection."""
        self._running = False
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:
                pass
        logger.info("BinanceMarketDataAdapter stopped")

    def _on_message(self, ws, raw: str) -> None:
        try:
            msg = json.loads(raw)
            k = msg.get("data", {}).get("k", {})
            if not k:
                return
            if not k.get("x"):   # x=True means candle is closed
                return
            self._dispatch_candle(k)
        except Exception:
            logger.warning("Failed to process kline message", exc_info=True)

    def _dispatch_candle(self, k: dict) -> None:
        from ztrade.core.events.market import CandleEvent

        candle = CandleEvent(
            instrument_id=k["s"].upper(),
            interval="1m",
            open=Decimal(k["o"]),
            high=Decimal(k["h"]),
            low=Decimal(k["l"]),
            close=Decimal(k["c"]),
            volume=Decimal(k["v"]),
            ts_open=k["t"],
            ts_close=k["T"],
            is_closed=True,
        )
        self._engine.on_raw_candle(candle)

    def _on_error(self, ws, error) -> None:
        logger.warning("Binance WS error: %s", error)
        if self._on_degraded is not None:
            self._on_degraded(f"Binance WS error: {error}")

    def _on_close(self, ws, close_status_code, close_msg) -> None:
        logger.warning(
            "Binance WS closed (code=%s): %s", close_status_code, close_msg
        )
        if self._running:
            logger.info("Reconnecting in 5 s...")
            time.sleep(5)
            self.start()
