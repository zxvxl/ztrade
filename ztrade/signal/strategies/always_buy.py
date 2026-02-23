"""AlwaysBuyStrategy — deterministic test strategy.

Emits a LONG signal on EVERY closed candle.
Used exclusively for E2E testing of the full pipeline.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Optional

from ztrade.core.entities.signal import Signal, SignalType
from ztrade.core.events.market import CandleEvent
from ztrade.core.interfaces import IClock
from ztrade.signal.base_strategy import BaseStrategy


class AlwaysBuyStrategy(BaseStrategy):
    """Emits a LONG signal on every closed candle.

    Args:
        clock:         IClock instance.
        instrument_id: Target instrument, e.g. "BTCUSDT".
        quantity:      Fixed order quantity per signal.
    """

    def __init__(
        self,
        clock: IClock,
        instrument_id: str = "BTCUSDT",
        quantity: Decimal = Decimal("0.01"),
    ) -> None:
        super().__init__(clock)
        self._instrument_id = instrument_id
        self._quantity = quantity

    @property
    def strategy_id(self) -> str:
        return "always_buy_test"

    @property
    def instruments(self) -> list[str]:
        return [self._instrument_id]

    def on_candle(self, candle: CandleEvent) -> Optional[Signal]:
        """Always emit LONG with a 2% stop-loss below close."""
        stop_loss = candle.close * Decimal("0.98")
        take_profit = candle.close * Decimal("1.04")
        return self.make_signal(
            instrument_id=candle.instrument_id,
            signal_type=SignalType.LONG,
            stop_loss=stop_loss,
            take_profit=take_profit,
            quantity=self._quantity,
        )
