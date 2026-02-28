"""TradingView webhook route."""

from __future__ import annotations

import logging
import os

from fastapi import APIRouter, HTTPException, Request

from ztrade.webapi.auth import verify_webhook_signature
from ztrade.webapi import deps
from ztrade.webapi.schemas import WebhookResponse, WebhookSignal

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/webhook", tags=["webhook"])


@router.post("/tradingview", response_model=WebhookResponse)
async def tradingview_webhook(signal: WebhookSignal, request: Request):
    """Receive TradingView alert and route to the appropriate trading node.

    TradingView alert message format (JSON):
      {
        "strategy": "ma_cross",
        "exchange": "binance",
        "instrument_id": "BTCUSDT",
        "action": "LONG",
        "price": 42000,
        "stop_loss": 41000
      }
    """
    webhook_secret = os.environ.get("ZTRADE_WEBHOOK_SECRET", "")
    if not webhook_secret:
        # Webhook secret must be configured — open webhooks are a security risk.
        raise HTTPException(
            status_code=403,
            detail="Webhook endpoint disabled: set ZTRADE_WEBHOOK_SECRET to enable",
        )
    sig = request.headers.get("X-Webhook-Signature", "")
    body = await request.body()
    if not verify_webhook_signature(body, sig, webhook_secret):
        raise HTTPException(status_code=403, detail="Invalid webhook signature")

    logger.info(
        "Webhook: %s %s on %s via %s",
        signal.action, signal.instrument_id, signal.exchange, signal.strategy,
    )

    try:
        node = deps.get_node_or_404(signal.exchange, "live")
    except Exception:
        node = None

    if node is None:
        # Try to queue via Redis
        import json
        payload = {
            "type": "SIGNAL",
            "strategy": signal.strategy,
            "instrument_id": signal.instrument_id,
            "action": signal.action,
            "price": str(signal.price) if signal.price else None,
            "stop_loss": str(signal.stop_loss) if signal.stop_loss else None,
        }
        queued = deps.send_redis_command(signal.exchange, payload)
        if queued:
            return WebhookResponse(
                received=True,
                routed_to=signal.exchange,
                message="Signal queued via Redis",
            )
        return WebhookResponse(
            received=True,
            routed_to=None,
            message=f"Node '{signal.exchange}' not reachable; signal logged only",
        )

    # In-process: publish signal directly to message bus
    bus = getattr(node, "_bus", None)
    if bus:
        from decimal import Decimal
        from ztrade.core.events.risk import SignalEvent, SignalType
        from ztrade.infra.clock import SystemClock

        action_map = {"LONG": SignalType.LONG, "SHORT": SignalType.SHORT, "EXIT": SignalType.EXIT}
        signal_type = action_map.get(signal.action.upper())
        if signal_type:
            clock = getattr(node, "_clock", SystemClock())
            ev = SignalEvent(
                strategy_id=signal.strategy,
                instrument_id=signal.instrument_id,
                signal_type=signal_type,
                entry_price=signal.price or Decimal("0"),
                stop_loss=signal.stop_loss or Decimal("0"),
                ts_event=clock.timestamp_ms(),
                ts_init=clock.timestamp_ms(),
            )
            try:
                bus.publish(f"events.signal.{signal.strategy}", ev)
            except Exception as e:
                logger.error("Failed to publish signal to bus: %s", e)
                return WebhookResponse(
                    received=True, routed_to=signal.exchange, message=f"Signal publish failed: {e}",
                )
            return WebhookResponse(
                received=True, routed_to=signal.exchange, message="Signal published to bus",
            )

    return WebhookResponse(received=True, routed_to=None, message="Signal received but not routed")
