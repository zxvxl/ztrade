"""SimulatedMatching — order fill detection and BacktestExecutor.

SimulatedMatching checks whether a candle triggers a pending order:
  MARKET:       always fills at open
  LIMIT BUY:    fills when candle.low <= order.price
  LIMIT SELL:   fills when candle.high >= order.price
  STOP_MARKET:  fills when stop price is crossed
    BUY stop:   candle.high >= stop_price  (covering short)
    SELL stop:  candle.low  <= stop_price  (protecting long)

BacktestExecutor implements IExecutor and calls OrderProcessor.process()
directly for all order events, making OrderProcessor the single
publisher for events.order.* topics.

Reference: ADR-007, SYSTEM_ARCHITECTURE_v7.md §13
"""

from __future__ import annotations

import logging
import uuid
from decimal import Decimal
from typing import TYPE_CHECKING, Optional

from ztrade.core.entities.order import Order, OrderStatus
from ztrade.core.events.market import CandleEvent
from ztrade.core.events.order import OrderAccepted, OrderFilled, OrderSubmitted
from ztrade.core.interfaces import IClock, IExecutor
from ztrade.infra.cache import Cache

from .fee_model import BaseFeeModel, MakerTakerFeeModel
from .fill_model import BaseFillModel, SlippageFillModel

if TYPE_CHECKING:
    from ztrade.execution.order_processor import OrderProcessor

logger = logging.getLogger(__name__)


class SimulatedMatching:
    """Stateless order-fill detector for a single candle."""

    def should_fill(self, order: Order, candle: CandleEvent) -> bool:
        """Return True if the order would fill on the given candle."""
        if order.instrument_id != candle.instrument_id:
            return False
        if order.status not in (OrderStatus.ACCEPTED, OrderStatus.PARTIALLY_FILLED):
            return False

        ot = order.order_type

        if ot == "MARKET":
            return True

        if ot == "LIMIT":
            price = order.price
            if price is None:
                return False
            if order.side == "BUY":
                return candle.low <= price
            else:
                return candle.high >= price

        if ot == "STOP_MARKET":
            stop = order.stop_price
            if stop is None:
                return False
            if order.side == "SELL":   # protecting a long position
                return candle.low <= stop
            else:                       # covering a short position
                return candle.high >= stop

        return False


class BacktestExecutor(IExecutor):
    """Simulated executor for Backtest mode.

    Orders are filled when SimulatedMatching determines they should trigger
    on the current candle.  Call on_candle() once per closed bar.

    All order events are sent directly to OrderProcessor.process(),
    making OrderProcessor the single publisher for events.order.* topics.

    Args:
        clock:      IClock (SimulatedClock in backtest).
        cache:      Cache instance.
        fill_model: Strategy for determining fill price.
        fee_model:  Strategy for calculating commission.
    """

    def __init__(
        self,
        clock: IClock,
        cache: Cache,
        fill_model: Optional[BaseFillModel] = None,
        fee_model: Optional[BaseFeeModel] = None,
    ) -> None:
        self._clock = clock
        self._cache = cache
        self._matching = SimulatedMatching()
        self._fill_model = fill_model or SlippageFillModel()
        self._fee_model = fee_model or MakerTakerFeeModel()
        self._processor: Optional[OrderProcessor] = None
        # pending: client_order_id → Order
        self._pending: dict[str, Order] = {}

    def set_processor(self, processor: OrderProcessor) -> None:
        """Inject OrderProcessor reference (called by BacktestEngine/ExecutionEngine)."""
        self._processor = processor

    # ---- IExecutor interface -----------------------------------------------

    def submit_order(self, order: Order) -> None:
        assert self._processor is not None, "OrderProcessor not set. Call set_processor() first."
        ts = self._clock.timestamp_ms()

        # Process Submitted → Accepted through OrderProcessor
        submitted = OrderSubmitted(
            event_id=str(uuid.uuid4()),
            client_order_id=order.client_order_id,
            instrument_id=order.instrument_id,
            strategy_id=order.strategy_id,
            ts_event=ts,
            ts_init=ts,
        )
        self._processor.process(submitted)

        venue_id = f"BT-{uuid.uuid4().hex[:8].upper()}"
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

        # MARKET orders fill immediately on the current candle open
        if order.order_type == "MARKET":
            candles = self._cache.get_candles(order.instrument_id, "1m", n=1)
            if candles:
                self._emit_fill(order, candles[-1])
                return

        self._pending[order.client_order_id] = order

    def cancel_order(self, client_order_id: str) -> None:
        self._pending.pop(client_order_id, None)

    # ---- Candle-driven fill simulation ------------------------------------

    def on_candle(self, candle: CandleEvent) -> None:
        """Process a closed candle — fill any triggered orders."""
        filled_ids: list[str] = []
        for coid, order in list(self._pending.items()):
            if self._matching.should_fill(order, candle):
                self._emit_fill(order, candle)
                filled_ids.append(coid)
        for coid in filled_ids:
            self._pending.pop(coid, None)

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    # ---- Internal helpers -------------------------------------------------

    def _emit_fill(self, order: Order, candle: CandleEvent) -> None:
        fill_px = self._fill_model.fill_price(order, candle)
        commission = self._fee_model.commission(order, order.quantity, fill_px)
        ts = self._clock.timestamp_ms()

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
            "Backtest fill: %s %s qty=%s @%s fee=%s",
            order.side, order.instrument_id, order.quantity, fill_px, commission,
        )
