"""ExecutionEngine — order lifecycle management and routing.

Reference: SYSTEM_ARCHITECTURE_v7.md §7.5 (ExecutionEngine)
           ADR-018 §3 (event sourcing)

Responsibilities:
1. Subscribe to RiskDecisionEvent; on APPROVED → create and submit order.
2. Track orders via OrderProcessor (which is the single publisher for order events).
3. Enforce client_order_id idempotency (reject duplicate init events).
4. Retry transient submission failures with exponential backoff.
5. Isolate blocking executor calls in a thread pool.

Flow:
  RiskDecisionEvent(APPROVED)
    └─ create OrderInitialized
    └─ OrderProcessor.process(init) → Order registered
    └─ IExecutor.submit_order(order)  [in thread pool]
    └─ Executor calls OrderProcessor.process() directly for all subsequent events
"""

from __future__ import annotations

import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from typing import Any, Optional

from ztrade.core.decision_trace import IntentStatus, OrderIntent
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

# Retry configuration
_MAX_SUBMIT_RETRIES = 3
_RETRY_BASE_DELAY_S = 0.5


def _is_retryable(error: Exception) -> bool:
    """Determine if an executor error is transient and retryable."""
    msg = str(error).lower()
    # Network / timeout errors are retryable
    retryable_keywords = ("network", "timeout", "urlopen", "connection", "temporary")
    return any(kw in msg for kw in retryable_keywords)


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
        node_id: str = "unknown",
        decision_store: Any | None = None,
    ) -> None:
        self._clock = clock
        self._bus = bus
        self._cache = cache
        self._executor = executor
        self._processor = processor or OrderProcessor(cache=cache, bus=bus)
        self._leverage = default_leverage
        self._node_id = node_id
        self._decision_store = decision_store

        # Track active order intents for decision logging
        self._active_intents: dict[str, OrderIntent] = {}

        # Thread pool for non-blocking executor calls (live mode HTTP)
        self._thread_pool = ThreadPoolExecutor(
            max_workers=2, thread_name_prefix="executor",
        )

        # Wire executor to OrderProcessor (for direct event processing)
        if hasattr(executor, 'set_processor'):
            executor.set_processor(self._processor)

        # Subscribe to risk decisions (approved signals become orders)
        self._bus.subscribe("events.risk_decision.*", self._on_risk_decision)

        logger.info("ExecutionEngine initialized (node_id=%s)", node_id)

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
        self._submit_with_retry(order)
        logger.info(
            "Stop order %s submitted: %s %s qty=%s @%s",
            coid, side, instrument_id, quantity, stop_price,
            extra={"instrument_id": instrument_id, "client_order_id": coid},
        )
        return coid

    def close_position(
        self,
        instrument_id: str,
        strategy_id: str | None = None,
        reason: str = "manual",
    ) -> list[str]:
        """Close open position(s) by submitting market EXIT orders.

        Used by CommandHandler CMD_CLOSE_POSITION.

        Args:
            instrument_id: Instrument to close (e.g. "BTCUSDT").
            strategy_id:   Optional filter; None = close all strategies for this instrument.
            reason:        Close reason for logging.

        Returns:
            List of client_order_ids created.
        """
        positions = self._cache.get_all_positions()
        order_ids: list[str] = []

        for key, pos in positions.items():
            pos_instrument = (
                pos.get("instrument_id", "") if isinstance(pos, dict)
                else getattr(pos, "instrument_id", "")
            )
            pos_strategy = (
                pos.get("strategy_id", "") if isinstance(pos, dict)
                else getattr(pos, "strategy_id", "")
            )

            if pos_instrument != instrument_id:
                continue
            if strategy_id and pos_strategy != strategy_id:
                continue

            # Determine close direction (opposite of position side)
            pos_side = (
                pos.get("side", "LONG") if isinstance(pos, dict)
                else getattr(pos, "side", "LONG")
            )
            if hasattr(pos_side, "value"):
                pos_side = pos_side.value
            close_side = "SELL" if pos_side == "LONG" else "BUY"

            # Get position quantity
            pos_qty = (
                pos.get("quantity", 0) if isinstance(pos, dict)
                else getattr(pos, "quantity", 0)
            )
            qty = Decimal(str(pos_qty))
            if qty <= 0:
                continue

            coid = f"CLOSE-{uuid.uuid4().hex[:12]}"
            ts = self._clock.timestamp_ms()

            init = OrderInitialized(
                event_id=str(uuid.uuid4()),
                client_order_id=coid,
                instrument_id=instrument_id,
                strategy_id=pos_strategy,
                ts_event=ts,
                ts_init=ts,
                order_type=_MARKET,
                side=close_side,
                quantity=qty,
                reduce_only=True,
            )
            order = self._processor.process(init)
            self._thread_pool.submit(self._submit_with_retry, order)
            order_ids.append(coid)

            logger.info(
                "Manual close order %s: %s %s qty=%s reason=%s",
                coid, close_side, instrument_id, qty, reason,
            )

        return order_ids

    def cancel_order(self, client_order_id: str) -> None:
        """Request cancellation of an active order."""
        self._executor.cancel_order(client_order_id)

    @property
    def processor(self) -> OrderProcessor:
        return self._processor

    def shutdown(self) -> None:
        """Shut down the thread pool (called during node stop)."""
        self._thread_pool.shutdown(wait=False)

    # ---- Retry logic ------------------------------------------------------

    def _submit_with_retry(self, order) -> None:
        """Submit order with retry on transient failures."""
        for attempt in range(_MAX_SUBMIT_RETRIES):
            try:
                self._executor.submit_order(order)
                return
            except Exception as e:
                if attempt < _MAX_SUBMIT_RETRIES - 1 and _is_retryable(e):
                    delay = _RETRY_BASE_DELAY_S * (2 ** attempt)
                    logger.warning(
                        "Order %s submit failed (attempt %d/%d), retrying in %.1fs: %s",
                        getattr(order, "client_order_id", "?"),
                        attempt + 1, _MAX_SUBMIT_RETRIES, delay, e,
                    )
                    time.sleep(delay)
                else:
                    logger.error(
                        "Order %s submit failed permanently: %s",
                        getattr(order, "client_order_id", "?"), e,
                    )
                    raise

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

        # Create and save order intent for decision logging
        intent = self._create_order_intent(
            signal_id=signal.signal_id if hasattr(signal, 'signal_id') else "",
            instrument_id=signal.instrument_id,
            strategy_id=signal.strategy_id,
            direction=st_value,
            side=side,
            qty=qty,
            client_order_id=coid,
        )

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
            signal_id=signal.signal_id if hasattr(signal, 'signal_id') else None,
        )
        order = self._processor.process(init)

        # Update intent status to SUBMITTING
        self._update_intent_status(coid, IntentStatus.SUBMITTING, reason="Order initialized")

        logger.info(
            "Order %s created from signal %s: %s %s qty=%s",
            coid, signal.signal_id, side, signal.instrument_id, qty,
            extra={"instrument_id": signal.instrument_id, "client_order_id": coid},
        )

        # Submit in thread pool to avoid blocking the event bus
        self._thread_pool.submit(self._submit_and_track, order, coid)

    # ---- Order intent logging ---------------------------------------------

    def _create_order_intent(
        self,
        signal_id: str,
        instrument_id: str,
        strategy_id: str,
        direction: str,
        side: str,
        qty: Decimal,
        client_order_id: str,
    ) -> OrderIntent:
        """Create and save order intent for decision logging."""
        intent = OrderIntent(
            intent_id=OrderIntent.generate_id(),
            signal_id=signal_id,
            exchange=self._node_id.split("_")[0] if "_" in self._node_id else self._node_id,
            symbol=instrument_id,
            direction=direction,
            action="OPEN" if direction in ("LONG", "SHORT") else "CLOSE",
            requested_qty=qty,
            approved_qty=qty,
            status=IntentStatus.PENDING,
            parent_order_id=client_order_id,
            created_at_ms=self._clock.timestamp_ms(),
            updated_at_ms=self._clock.timestamp_ms(),
        )

        self._active_intents[client_order_id] = intent

        # Save to decision store
        if self._decision_store:
            self._decision_store.save_order_intent(intent, node_id=self._node_id)

        return intent

    def _update_intent_status(
        self,
        client_order_id: str,
        new_status: IntentStatus,
        reason: str = "",
    ) -> None:
        """Update order intent status."""
        intent = self._active_intents.get(client_order_id)
        if intent is None:
            return

        intent.transition_to(
            new_status=new_status,
            actor="system",
            reason=reason,
            timestamp_ms=self._clock.timestamp_ms(),
        )

        # Save to decision store
        if self._decision_store:
            self._decision_store.save_order_intent(intent, node_id=self._node_id)

        # Clean up if order is closed
        if intent.is_closed:
            del self._active_intents[client_order_id]

    def _submit_and_track(self, order, client_order_id: str) -> None:
        """Submit order with tracking."""
        try:
            self._submit_with_retry(order)
            self._update_intent_status(
                client_order_id,
                IntentStatus.SUBMITTED,
                reason="Order submitted to exchange",
            )
        except Exception as e:
            self._update_intent_status(
                client_order_id,
                IntentStatus.REJECTED,
                reason=f"Submit failed: {e}",
            )
