"""BaseStrategy — abstract base class for all trading strategies.

Reference: SYSTEM_ARCHITECTURE_v7.md §7.4 (SignalEngine)

Contract:
- on_candle() receives closed CandleEvents and returns a Signal or None.
- on_risk_decision() is a notification callback; strategies MUST NOT generate
  new signals inside it (enforced by SignalEngine via the FilterChain).
- Strategies are single-threaded; SignalEngine calls them sequentially.
- All time access MUST go through self.clock (never datetime.now()).
"""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from decimal import Decimal
from typing import TYPE_CHECKING, Optional

from ztrade.core.entities.signal import Signal, SignalType
from ztrade.core.events.market import CandleEvent
from ztrade.core.events.risk import RiskDecisionEvent
from ztrade.core.interfaces import IClock

if TYPE_CHECKING:
    pass


class BaseStrategy(ABC):
    """Abstract base class for all Z-Trade strategies.

    Subclasses must implement:
        - strategy_id (property)
        - instruments (property) — list of instrument_id strings to subscribe to
        - on_candle(candle) -> Signal | None

    Example:
        class MyStrategy(BaseStrategy):
            @property
            def strategy_id(self) -> str:
                return "my_strategy_v1"

            @property
            def instruments(self) -> list[str]:
                return ["BTCUSDT"]

            def on_candle(self, candle: CandleEvent) -> Signal | None:
                if should_buy(candle):
                    return self.make_signal(
                        candle.instrument_id,
                        SignalType.LONG,
                        stop_loss=candle.close * Decimal("0.98"),
                    )
                return None
    """

    def __init__(self, clock: IClock) -> None:
        self._clock = clock

    @property
    def clock(self) -> IClock:
        return self._clock

    @property
    @abstractmethod
    def strategy_id(self) -> str:
        """Unique identifier for this strategy instance."""

    @property
    @abstractmethod
    def instruments(self) -> list[str]:
        """List of instrument_ids this strategy wants candle data for."""

    @abstractmethod
    def on_candle(self, candle: CandleEvent) -> Optional[Signal]:
        """Process a closed candle and optionally emit a trading signal.

        Args:
            candle: A closed CandleEvent (is_closed=True guaranteed by SignalEngine).

        Returns:
            A Signal if a trade should be considered, or None.
        """

    def on_risk_decision(self, decision: RiskDecisionEvent) -> None:
        """Notification of the risk engine's verdict on a prior signal.

        This is a read-only callback.  Strategies MUST NOT call make_signal()
        or emit any signal here; SignalEngine will discard any return value.

        Args:
            decision: The RiskDecisionEvent from the risk engine.
        """

    def make_signal(
        self,
        instrument_id: str,
        signal_type: SignalType,
        stop_loss: Decimal,
        take_profit: Optional[Decimal] = None,
        quantity: Optional[Decimal] = None,
    ) -> Signal:
        """Convenience factory for building a Signal with a unique ID and timestamp.

        Args:
            instrument_id: Target instrument.
            signal_type:   LONG / SHORT / EXIT.
            stop_loss:     Required stop-loss price.
            take_profit:   Optional take-profit price.
            quantity:      Optional quantity hint (risk engine may adjust).

        Returns:
            A fully-formed Signal ready to be returned from on_candle().
        """
        return Signal(
            signal_id=str(uuid.uuid4()),
            strategy_id=self.strategy_id,
            instrument_id=instrument_id,
            signal_type=signal_type,
            stop_loss=stop_loss,
            take_profit=take_profit,
            quantity=quantity,
            ts=self._clock.timestamp_ms(),
        )
