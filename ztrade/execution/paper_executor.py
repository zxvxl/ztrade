"""PaperExecutor — simulated order executor for Paper mode.

Reference: SYSTEM_ARCHITECTURE_v7.md §8 (Paper Mode)
           ADR-008 (Running Modes)

In Paper mode, orders go through the same lifecycle as Live:
  OrderInitialized → OrderSubmitted → OrderAccepted → OrderFilled

Fills are simulated at the close price of the next closed candle.
Stop/Market orders fill immediately at the current best price.

The PaperExecutor calls OrderProcessor.process() directly for all
order events, making OrderProcessor the single publisher for
events.order.* topics.
"""

from __future__ import annotations

import logging
import uuid
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Optional

from ztrade.backtest.fee_model import BaseFeeModel, MakerTakerFeeModel
from ztrade.core.entities.order import Order, OrderStatus
from ztrade.core.events.order import OrderAccepted, OrderCanceled, OrderFilled, OrderSubmitted
from ztrade.core.interfaces import IClock, IExecutor
from ztrade.infra.cache import Cache

if TYPE_CHECKING:
    from ztrade.execution.order_processor import OrderProcessor

logger = logging.getLogger(__name__)

# Fill latency simulation (one candle bar)
_FILL_SLIPPAGE_PCT = Decimal("0.0005")  # 0.05% taker slippage


class PaperExecutor(IExecutor):
    """Simulates order execution for Paper and Backtest modes.

    submit_order() → immediately emits OrderSubmitted + OrderAccepted.
    Fills are deferred until on_candle() is called with a closed bar.

    All order events are sent directly to OrderProcessor.process(),
    making OrderProcessor the single publisher for events.order.* topics.

    Args:
        clock:   IClock instance.
        cache:   Cache instance (for reading last prices).
        fee_model: Fee model for commission calculation (default MakerTakerFeeModel).
        slippage_pct: Simulated taker slippage (default 0.05%).
        connection_manager: Optional connection health tracker.
    """

    def __init__(
        self,
        clock: IClock,
        cache: Cache,
        fee_model: Optional[BaseFeeModel] = None,
        slippage_pct: Decimal = _FILL_SLIPPAGE_PCT,
        connection_manager: Optional[Any] = None,
    ) -> None:
        self._clock = clock
        self._cache = cache
        self._fee_model = fee_model or MakerTakerFeeModel()
        self._slippage = slippage_pct
        self._cm = connection_manager
        self._processor: Optional[OrderProcessor] = None
        if self._cm:
            self._cm.on_private_ws_connected()
        # Pending orders waiting for next candle to fill
        self._pending: dict[str, Order] = {}  # client_order_id -> order

    def set_processor(self, processor: OrderProcessor) -> None:
        """Inject OrderProcessor reference (called by ExecutionEngine)."""
        self._processor = processor

    # ---- IExecutor interface -----------------------------------------------

    def submit_order(self, order: Order) -> None:
        """Simulate order submission — immediately accepted."""
        if self._processor is None:
            raise RuntimeError("OrderProcessor not set. Call set_processor() first.")
        ts = self._clock.timestamp_ms()

        # Process OrderSubmitted through OrderProcessor
        submitted = OrderSubmitted(
            event_id=str(uuid.uuid4()),
            client_order_id=order.client_order_id,
            instrument_id=order.instrument_id,
            strategy_id=order.strategy_id,
            ts_event=ts,
            ts_init=ts,
        )
        self._processor.process(submitted)

        # Process OrderAccepted with synthetic venue_order_id
        venue_id = f"PAPER-{uuid.uuid4().hex[:8].upper()}"
        accepted = OrderAccepted(
            event_id=str(uuid.uuid4()),
            client_order_id=order.client_order_id,
            instrument_id=order.instrument_id,
            strategy_id=order.strategy_id,
            ts_event=ts,
            ts_init=ts,
            venue_order_id=venue_id,
        )
        self._processor.process(accepted)

        # MARKET orders fill immediately at current last price
        if order.order_type == "MARKET":
            self._fill_now(order)
        elif order.order_type == "STOP_MARKET":
            # STOP_MARKET: queue and wait for price to cross stop_price on candle close.
            # Trigger condition:
            #   SELL stop (long protection): close_price <= stop_price
            #   BUY  stop (short protection): close_price >= stop_price
            self._pending[order.client_order_id] = order
            logger.debug(
                "PaperExecutor: STOP_MARKET queued %s stop_price=%s side=%s",
                order.client_order_id, order.stop_price, order.side,
            )
        else:
            # LIMIT orders queue until price is reached
            self._pending[order.client_order_id] = order
            logger.debug("PaperExecutor: queued %s for deferred fill", order.client_order_id)

    def cancel_order(self, client_order_id: str) -> None:
        """Remove from pending queue and publish OrderCanceled event."""
        order = self._pending.pop(client_order_id, None)
        if order is None:
            return
        ts = self._clock.timestamp_ms()
        canceled = OrderCanceled(
            event_id=str(uuid.uuid4()),
            client_order_id=order.client_order_id,
            instrument_id=order.instrument_id,
            strategy_id=order.strategy_id,
            ts_event=ts,
            ts_init=ts,
        )
        self._processor.process(canceled)
        logger.debug("PaperExecutor: canceled pending order %s", client_order_id)

    # ---- Candle-driven fill simulation ------------------------------------

    def on_candle(self, instrument_id: str, close_price: Decimal) -> None:
        """Process a closed candle — attempt to fill pending orders.

        Called by ExecutionEngine (or BacktestEngine) on every closed bar.
        """
        to_fill = [
            (coid, order)
            for coid, order in list(self._pending.items())
            if order.instrument_id == instrument_id
            and order.status == OrderStatus.ACCEPTED
        ]

        for coid, order in to_fill:
            if order.order_type == "STOP_MARKET":
                # Only trigger if price has crossed the stop level
                stop = order.stop_price
                if stop is None:
                    # No stop price set — fill immediately (degenerate case)
                    triggered = True
                elif order.side == "SELL":
                    triggered = close_price <= stop  # long position stop
                else:  # BUY
                    triggered = close_price >= stop  # short position stop

                if not triggered:
                    continue  # keep waiting in pending queue

                # Fill at close price (best approximation for next-bar fill)
                fill_px = close_price
            else:
                fill_px = self._calc_fill_price(order, close_price)

            self._fill_now(order, fill_px=fill_px)
            self._pending.pop(coid, None)

    # ---- Internal helpers -------------------------------------------------

    def _fill_now(self, order: Order, fill_px: Optional[Decimal] = None) -> None:
        """Emit an OrderFilled event for the order."""
        if fill_px is None:
            # Use last available candle close as fill price
            candles = self._cache.get_candles(order.instrument_id, "1m", n=1)
            if candles:
                fill_px = candles[-1].close
            elif order.price:
                fill_px = order.price
            else:
                logger.warning(
                    "PaperExecutor: no price available for %s, skipping fill",
                    order.client_order_id,
                )
                return

        ts = self._clock.timestamp_ms()
        commission = self._fee_model.commission(order, order.quantity, fill_px)

        filled = OrderFilled(
            event_id=str(uuid.uuid4()),
            client_order_id=order.client_order_id,
            instrument_id=order.instrument_id,
            strategy_id=order.strategy_id,
            ts_event=ts,
            ts_init=ts,
            trade_id=str(uuid.uuid4()),
            order_side=order.side,
            last_qty=order.quantity,
            last_px=fill_px,
            commission=commission,
            position_id="",
            signal_id=getattr(order, 'signal_id', None),
        )
        self._processor.process(filled)
        logger.debug(
            "PaperExecutor: filled %s at %s (qty=%s)",
            order.client_order_id, fill_px, order.quantity,
        )

    def _calc_fill_price(self, order: Order, close_price: Decimal) -> Decimal:
        """Apply slippage to simulate realistic fill price."""
        if order.side == "BUY":
            return close_price * (1 + self._slippage)
        return close_price * (1 - self._slippage)
