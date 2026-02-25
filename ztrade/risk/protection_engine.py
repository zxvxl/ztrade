"""ProtectionEngine — dual-layer stop loss and position protection.

Reference: ADR-015 (ProtectionEngine)

Dual-layer protection:
  Layer 1 (Primary):  Exchange STOP_MARKET order via ExecutionEngine.
  Layer 2 (Backup):   Local price monitoring on every CandleEvent.

Stop loss state machine per protection:
  PENDING → ACTIVE → TRIGGERED
      └─ (failure/timeout) → FAILED → local monitoring → MARKET close

One-position-one-stop constraint:
  Each position has at most one active stop order at a time.

Subscriptions:
  events.position.* — PositionOpened/Changed/Closed
  events.order.*    — OrderAccepted/OrderFilled (to track SL confirmation)
  events.candle.*   — Local price monitoring

ProtectionEngine does NOT calculate stop prices — those come from SignalEvent.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Optional, TYPE_CHECKING

from ztrade.core.events.position import PositionClosed, PositionOpened
from ztrade.core.events.market import CandleEvent
from ztrade.core.events.order import OrderAccepted, OrderFilled
from ztrade.core.events.system import AlertEvent, AlertLevel
from ztrade.core.interfaces import IClock, IMessageBus
from ztrade.infra.cache import Cache

if TYPE_CHECKING:
    from ztrade.execution.execution_engine import ExecutionEngine

logger = logging.getLogger(__name__)

# Local monitoring trigger tolerances (ADR-015 §3)
_LONG_TRIGGER_TOLERANCE = Decimal("1.001")   # price <= stop × 1.001
_SHORT_TRIGGER_TOLERANCE = Decimal("0.999")  # price >= stop × 0.999

# Exchange confirmation timeout (seconds)
_CONFIRMATION_TIMEOUT_S = 30

# Max stop-loss submission retries
_MAX_RETRIES = 3


class StopStatus(str, Enum):
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    TRIGGERED = "TRIGGERED"
    FAILED = "FAILED"
    CANCELED = "CANCELED"


@dataclass
class Protection:
    """Per-position protection record."""

    position_id: str
    instrument_id: str
    strategy_id: str
    direction: str               # "LONG" / "SHORT"
    quantity: Decimal

    # Stop loss
    stop_price: Decimal
    stop_order_id: Optional[str] = None
    stop_status: StopStatus = StopStatus.PENDING
    exchange_confirmed: bool = False

    # Take profit (optional)
    take_profit_price: Optional[Decimal] = None
    take_profit_order_id: Optional[str] = None

    # Retry tracking
    retry_count: int = 0
    submitted_at_ms: int = 0

    # Local monitoring fallback
    local_monitoring: bool = False

    # Timestamps
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def touch(self) -> None:
        self.updated_at = datetime.now(timezone.utc)


class ProtectionEngine:
    """Manages stop loss / take profit orders for all open positions.

    Args:
        clock:   IClock instance.
        bus:     IMessageBus instance.
        cache:   Cache instance.
        execution_engine: ExecutionEngine reference (for submitting stop orders).
    """

    def __init__(
        self,
        clock: IClock,
        bus: IMessageBus,
        cache: Cache,
        execution_engine: "ExecutionEngine",
    ) -> None:
        self._clock = clock
        self._bus = bus
        self._cache = cache
        self._exec = execution_engine

        # position_id → Protection
        self._protections: dict[str, Protection] = {}
        # stop_order_id → position_id (reverse lookup)
        self._stop_order_index: dict[str, str] = {}

        # Subscribe to position and order events
        self._bus.subscribe("events.position.*", self._on_position_event)
        self._bus.subscribe("events.order.*", self._on_order_event)
        self._bus.subscribe("events.candle.*", self._on_candle)

        logger.info("ProtectionEngine initialized")

    # ---- Public API -------------------------------------------------------

    def register_protection(
        self,
        position_id: str,
        instrument_id: str,
        strategy_id: str,
        direction: str,
        quantity: Decimal,
        stop_price: Decimal,
        take_profit_price: Optional[Decimal] = None,
    ) -> None:
        """Register a new protection and submit the stop order immediately."""
        if position_id in self._protections:
            logger.warning("Protection for %s already exists", position_id)
            return

        prot = Protection(
            position_id=position_id,
            instrument_id=instrument_id,
            strategy_id=strategy_id,
            direction=direction,
            quantity=quantity,
            stop_price=stop_price,
            take_profit_price=take_profit_price,
            submitted_at_ms=self._clock.timestamp_ms(),
        )
        self._protections[position_id] = prot
        self._submit_stop(prot)

    def update_stop_price(self, position_id: str, new_stop_price: Decimal) -> None:
        """Modify stop price: cancel existing order + submit new one."""
        prot = self._protections.get(position_id)
        if prot is None:
            return
        if prot.stop_order_id:
            self._exec.cancel_order(prot.stop_order_id)
            self._stop_order_index.pop(prot.stop_order_id, None)
        prot.stop_price = new_stop_price
        prot.stop_status = StopStatus.PENDING
        prot.exchange_confirmed = False
        prot.retry_count = 0
        prot.submitted_at_ms = self._clock.timestamp_ms()
        prot.touch()
        self._submit_stop(prot)

    def get_protection(self, position_id: str) -> Optional[Protection]:
        return self._protections.get(position_id)

    # ---- Event handlers ---------------------------------------------------

    def _on_position_event(self, event) -> None:
        if isinstance(event, PositionOpened):
            # PositionOpened carries stop_loss from the original signal via
            # opening_fill → but SignalEvent.stop_loss is upstream.
            # ProtectionEngine expects explicit register_protection() calls
            # from ExecutionEngine after an order is filled.
            # Here we just log unprotected positions for monitoring.
            if event.position_id not in self._protections:
                logger.warning(
                    "UNPROTECTED position detected: %s %s — call register_protection()",
                    event.instrument_id, event.position_id,
                )

        elif isinstance(event, PositionClosed):
            self._cleanup(event.position_id)

    def _on_order_event(self, event) -> None:
        if isinstance(event, OrderAccepted) and event.client_order_id:
            pos_id = self._stop_order_index.get(event.client_order_id)
            if pos_id:
                prot = self._protections.get(pos_id)
                if prot:
                    prot.stop_status = StopStatus.ACTIVE
                    prot.exchange_confirmed = True
                    prot.touch()
                    logger.debug(
                        "Stop order confirmed for position %s (SL@%s)",
                        pos_id, prot.stop_price,
                    )

        elif isinstance(event, OrderFilled) and event.client_order_id:
            pos_id = self._stop_order_index.get(event.client_order_id)
            if pos_id:
                prot = self._protections.get(pos_id)
                if prot:
                    prot.stop_status = StopStatus.TRIGGERED
                    prot.touch()
                    logger.info(
                        "Stop triggered for position %s at %s",
                        pos_id, event.last_px,
                    )

    def _on_candle(self, event: CandleEvent) -> None:
        """Local monitoring: check if price has breached stop level."""
        if not event.is_closed:
            return

        for prot in list(self._protections.values()):
            if prot.instrument_id != event.instrument_id:
                continue
            if prot.stop_status in (StopStatus.TRIGGERED, StopStatus.CANCELED):
                continue

            # Check exchange confirmation timeout
            if (
                prot.stop_status == StopStatus.PENDING
                and not prot.exchange_confirmed
                and prot.submitted_at_ms > 0
            ):
                elapsed_ms = self._clock.timestamp_ms() - prot.submitted_at_ms
                if elapsed_ms > _CONFIRMATION_TIMEOUT_S * 1000:
                    self._handle_stop_timeout(prot)

            # Local monitoring trigger
            if prot.local_monitoring or prot.stop_status == StopStatus.FAILED:
                self._check_local_trigger(prot, event.close)

    # ---- Internal helpers -------------------------------------------------

    def _submit_stop(self, prot: Protection) -> None:
        """Submit a STOP_MARKET order for the protection."""
        # Determine order side: LONG position → SELL to close; SHORT → BUY
        side = "SELL" if prot.direction == "LONG" else "BUY"
        coid = f"STOP-{uuid.uuid4().hex[:10]}"
        try:
            actual_coid = self._exec.submit_stop_order(
                instrument_id=prot.instrument_id,
                strategy_id=prot.strategy_id,
                side=side,
                quantity=prot.quantity,
                stop_price=prot.stop_price,
                client_order_id=coid,
            )
            prot.stop_order_id = actual_coid
            self._stop_order_index[actual_coid] = prot.position_id
            logger.info(
                "Stop order %s submitted for position %s @%s",
                actual_coid, prot.position_id, prot.stop_price,
                extra={"position_id": prot.position_id, "instrument_id": prot.instrument_id},
            )
        except Exception:
            logger.error(
                "Failed to submit stop for position %s (retry %d/%d)",
                prot.position_id, prot.retry_count + 1, _MAX_RETRIES,
                exc_info=True,
            )
            prot.retry_count += 1
            if prot.retry_count >= _MAX_RETRIES:
                self._escalate(prot)

    def _handle_stop_timeout(self, prot: Protection) -> None:
        logger.error(
            "Stop order for position %s not confirmed within %ds — escalating",
            prot.position_id, _CONFIRMATION_TIMEOUT_S,
        )
        self._escalate(prot)

    def _escalate(self, prot: Protection) -> None:
        """Escalation: enable local monitoring and send CRITICAL alert."""
        prot.stop_status = StopStatus.FAILED
        prot.local_monitoring = True
        prot.touch()

        alert = AlertEvent(
            alert_id=str(uuid.uuid4()),
            level=AlertLevel.CRITICAL,
            exchange="",
            message=(
                f"Stop loss FAILED for position {prot.position_id} "
                f"({prot.instrument_id} {prot.direction} @{prot.stop_price}); "
                "local monitoring activated"
            ),
            ts_event=self._clock.timestamp_ms(),
        )
        self._bus.publish("events.alert", alert)
        logger.critical(
            "Stop loss escalated for position %s — local monitoring active",
            prot.position_id,
            extra={"position_id": prot.position_id, "instrument_id": prot.instrument_id},
        )

    def _check_local_trigger(self, prot: Protection, last_price: Decimal) -> None:
        """Trigger condition for local monitoring (ADR-015 §3)."""
        triggered = False
        if prot.direction == "LONG":
            triggered = last_price <= prot.stop_price * _LONG_TRIGGER_TOLERANCE
        else:
            triggered = last_price >= prot.stop_price * _SHORT_TRIGGER_TOLERANCE

        if triggered:
            logger.warning(
                "Local stop trigger: position %s price=%s SL=%s — sending MARKET close",
                prot.position_id, last_price, prot.stop_price,
            )
            side = "SELL" if prot.direction == "LONG" else "BUY"
            try:
                self._exec.submit_stop_order(
                    instrument_id=prot.instrument_id,
                    strategy_id=prot.strategy_id,
                    side=side,
                    quantity=prot.quantity,
                    stop_price=last_price,  # MARKET at current price
                )
                prot.stop_status = StopStatus.TRIGGERED
                prot.local_monitoring = False
                prot.touch()
            except Exception:
                logger.critical(
                    "LOCAL MARKET CLOSE FAILED for position %s!",
                    prot.position_id, exc_info=True,
                )

    def _cleanup(self, position_id: str) -> None:
        """Remove protection after position is closed."""
        prot = self._protections.pop(position_id, None)
        if prot and prot.stop_order_id:
            self._stop_order_index.pop(prot.stop_order_id, None)
            # Cancel any still-pending stop order
            if prot.stop_status in (StopStatus.PENDING, StopStatus.ACTIVE):
                try:
                    self._exec.cancel_order(prot.stop_order_id)
                except Exception:
                    pass
        logger.debug("Protection cleaned up for position %s", position_id)
