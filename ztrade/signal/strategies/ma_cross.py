"""MACrossStrategy — simple moving-average crossover strategy (example).

Golden cross  (fast MA crosses above slow MA) → LONG signal.
Death  cross  (fast MA crosses below slow MA) → SHORT signal.

This strategy is provided as a reference implementation for testing and
onboarding.  It is NOT intended for live trading without further validation.
"""

from __future__ import annotations

from collections import deque
from decimal import Decimal
from typing import Optional

from ztrade.core.entities.signal import Signal, SignalType
from ztrade.core.events.market import CandleEvent
from ztrade.core.interfaces import IClock
from ztrade.signal.base_strategy import BaseStrategy

# Default stop-loss distance as a fraction of close price
_DEFAULT_STOP_PCT = Decimal("0.02")  # 2%


class MACrossStrategy(BaseStrategy):
    """Moving-average crossover strategy.

    Args:
        clock:        IClock instance.
        instrument_id: Instrument to trade (e.g. "BTCUSDT").
        fast_period:   Fast MA window (default 10).
        slow_period:   Slow MA window (default 30).
        stop_pct:      Stop-loss distance as fraction of close (default 0.02).
        strategy_id:   Override default strategy ID.
    """

    def __init__(
        self,
        clock: IClock,
        instrument_id: str,
        fast_period: int = 10,
        slow_period: int = 30,
        stop_pct: Decimal = _DEFAULT_STOP_PCT,
        strategy_id: str | None = None,
    ) -> None:
        super().__init__(clock)
        self._instrument_id = instrument_id
        self._fast_period = fast_period
        self._slow_period = slow_period
        self._stop_pct = stop_pct
        self._sid = strategy_id or f"ma_cross_{instrument_id}_{fast_period}_{slow_period}"

        self._closes: deque[Decimal] = deque(maxlen=slow_period)
        self._prev_fast_ma: Optional[Decimal] = None
        self._prev_slow_ma: Optional[Decimal] = None

    @property
    def strategy_id(self) -> str:
        return self._sid

    @property
    def instruments(self) -> list[str]:
        return [self._instrument_id]

    def on_candle(self, candle: CandleEvent) -> Optional[Signal]:
        if candle.instrument_id != self._instrument_id:
            return None

        self._closes.append(candle.close)

        if len(self._closes) < self._slow_period:
            return None

        fast_ma = self._sma(self._fast_period)
        slow_ma = self._sma(self._slow_period)

        signal: Optional[Signal] = None

        if self._prev_fast_ma is not None and self._prev_slow_ma is not None:
            was_above = self._prev_fast_ma > self._prev_slow_ma
            is_above = fast_ma > slow_ma

            if not was_above and is_above:
                # Golden cross → LONG
                stop = candle.close * (Decimal(1) - self._stop_pct)
                signal = self.make_signal(
                    candle.instrument_id,
                    SignalType.LONG,
                    stop_loss=stop,
                )

            elif was_above and not is_above:
                # Death cross → SHORT
                stop = candle.close * (Decimal(1) + self._stop_pct)
                signal = self.make_signal(
                    candle.instrument_id,
                    SignalType.SHORT,
                    stop_loss=stop,
                )

        self._prev_fast_ma = fast_ma
        self._prev_slow_ma = slow_ma
        return signal

    def _sma(self, period: int) -> Decimal:
        values = list(self._closes)[-period:]
        return sum(values, Decimal(0)) / Decimal(period)
