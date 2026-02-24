"""ExecutionEngine — order lifecycle management and routing.

Reference: SYSTEM_ARCHITECTURE_v7.md §7.5 (ExecutionEngine)
           ADR-018 §3 (event sourcing)

Responsibilities:
1. Subscribe to RiskDecisionEvent; on APPROVED → create and submit order.
2. Track orders via OrderProcessor (which is the single publisher for order events).
3. Enforce client_order_id idempotency (reject duplicate init events).

Flow:
  RiskDecisionEvent(APPROVED)
    └─ create OrderInitialized
    └─ OrderProcessor.process(init) → Order registered
    └─ IExecutor.submit_order(order)
    └─ Executor calls OrderProcessor.process() directly for all subsequent events
"""

from __future__ import annotations

import logging
import uuid
from decimal import Decimal
from typing import Optional

from ztrade.core.events.market import SignalType
from ztrade.core.events.order import (
    OrderAccepted, OrderCanceled, OrderExpired,
    OrderFilled, OrderInitialized, OrderRejected, OrderSubmitted,
)
from ztrade.core.events.risk import RiskDecision, RiskDecisionEvent
from ztrade.core.interfaces import IClock, IExecutor, IMessageBus
from ztrade.infra.cache import Cache

from .order_processor import OrderProcessor

logger = logging.getLogger(__name__)

# Order types recognized by this engine
_LIMIT = "LIMIT"
_MARKET = "MARKET"
_STOP_MARKET = "STOP_MARKET"


class ExecutionEngine:
    """Orchestrates order creation, submission, and fill tracking.

    Args:
        clock:     IClock for timestamps.
        bus:       IMessageBus for event routing.
        cache:     Cache for order/position state.
        executor:  IExecutor (live, paper, or backtest).
        processor: Optional OrderProcessor; created internally if not provided.
        default_leverage: Default leverage for new orders (informational).
    """

    def __init__(
        self,
        clock: IClock,
        bus: IMessageBus,
        cache: Cache,
        executor: IExecutor,
        processor: Optional[OrderProcessor] = None,
        default_leverage: int = 10,
    ) -> None:
        self._clock = clock
        self._bus = bus
        self._cache = cache
        self._executor = executor
        self._processor = processor or OrderProcessor(cache=cache, bus=bus)
        self._leverage = default_leverage

        # Wire executor to OrderProcessor (for direct event processing)
        if hasattr(executor, 'set_processor'):
            executor.set_processor(self._processor)

        # Subscribe to risk decisions (approved signals become orders)
        self._bus.subscribe("events.risk_decision.*", self._on_risk_decision)

        logger.info("ExecutionEngine initialized")

    # ---- Public API -------------------------------------------------------

    def submit_stop_order(
        self,
        instrument_id: str,
        strategy_id: str,
        side: str,
        quantity: Decimal,
        stop_price: Decimal,
        client_order_id: Optional[str] = None,
    ) -> str:
        """Submit a STOP_MARKET order (used by ProtectionEngine).

        Returns:
            client_order_id of the submitted order.
        """
        coid = client_order_id or f"SL-{uuid.uuid4().hex[:12]}"
        ts = self._clock.timestamp_ms()
        init = OrderInitialized(
            event_id=str(uuid.uuid4()),
            client_order_id=coid,
            instrument_id=instrument_id,
            strategy_id=strategy_id,
            ts_event=ts,
            ts_init=ts,
            order_type=_STOP_MARKET,
            side=side,
            quantity=quantity,
            stop_price=stop_price,
        )
        order = self._processor.process(init)
        self._executor.submit_order(order)
        logger.info(
            "Stop order %s submitted: %s %s qty=%s @%s",
            coid, side, instrument_id, quantity, stop_price,
        )
        return coid

    def cancel_order(self, client_order_id: str) -> None:
        """Request cancellation of an active order."""
        self._executor.cancel_order(client_order_id)

    @property
    def processor(self) -> OrderProcessor:
        return self._processor

    # ---- Event handlers ---------------------------------------------------

    def _on_risk_decision(self, event: RiskDecisionEvent) -> None:
        """Convert approved risk decisions into orders."""
        if event.decision != RiskDecision.APPROVED:
            return

        signal = event.signal_event
        qty = event.adjusted_quantity

        # Map signal type to order side (compare by .value to handle both
        # entities.signal.SignalType and events.market.SignalType)
        st_value = signal.signal_type.value if hasattr(signal.signal_type, "value") else str(signal.signal_type)
        if st_value == "LONG":
            side = "BUY"
            if qty <= 0:
                logger.warning(
                    "Approved signal %s has zero quantity, skipping",
                    signal.signal_id,
                )
                return
        elif st_value == "SHORT":
            side = "SELL"
            if qty <= 0:
                logger.warning(
                    "Approved signal %s has zero quantity, skipping",
                    signal.signal_id,
                )
                return
        else:  # EXIT — determine side and qty from current position
            positions = self._cache.get_all_positions()
            pos_key = f"{signal.strategy_id}:{signal.instrument_id}"
            pos = positions.get(pos_key)
            if pos is None:
                logger.warning(
                    "EXIT signal for %s but no position found", signal.instrument_id
                )
                return
            # Determine close direction from position side
            pos_side = pos.get("side", "LONG") if isinstance(pos, dict) else getattr(pos, "side", "LONG")
            if hasattr(pos_side, "value"):
                pos_side = pos_side.value
            side = "BUY" if pos_side == "SHORT" else "SELL"
            # If qty is zero/unset, use position quantity
            if qty <= 0:
                pos_qty = pos.get("quantity", 0) if isinstance(pos, dict) else getattr(pos, "quantity", 0)
                qty = Decimal(str(pos_qty))
            if qty <= 0:
                logger.warning("EXIT signal qty=0 after position lookup for %s", signal.instrument_id)
                return

        coid = f"ORD-{uuid.uuid4().hex[:12]}"
        ts = self._clock.timestamp_ms()

        init = OrderInitialized(
            event_id=str(uuid.uuid4()),
            client_order_id=coid,
            instrument_id=signal.instrument_id,
            strategy_id=signal.strategy_id,
            ts_event=ts,
            ts_init=ts,
            order_type=_MARKET,
            side=side,
            quantity=qty,
        )
        order = self._processor.process(init)
        logger.info(
            "Order %s created from signal %s: %s %s qty=%s",
            coid, signal.signal_id, side, signal.instrument_id, qty,
        )
        self._executor.submit_order(order)

