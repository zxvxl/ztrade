"""Fill price models for backtest simulation.

Three models of increasing realism:
  BestPriceFillModel    — fill at exact limit/stop price (optimistic)
  SlippageFillModel     — add fixed-pct slippage to simulate market impact
  VolumeAwareFillModel  — slippage scales with order size / candle volume

Reference: SYSTEM_ARCHITECTURE_v7.md §13 (Backtest)
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from decimal import Decimal

from ztrade.core.entities.order import Order
from ztrade.core.events.market import CandleEvent


class BaseFillModel(ABC):
    """Abstract fill price model."""

    @abstractmethod
    def fill_price(self, order: Order, candle: CandleEvent) -> Decimal:
        """Return simulated fill price for the order on the given candle."""


class BestPriceFillModel(BaseFillModel):
    """Fill at the theoretical best price (no slippage).

    - LIMIT BUY:        filled at order.price (or candle.open if gapped down)
    - LIMIT SELL:       filled at order.price (or candle.open if gapped up)
    - MARKET / STOP:    filled at candle.open
    """

    def fill_price(self, order: Order, candle: CandleEvent) -> Decimal:
        if order.order_type in ("MARKET", "STOP_MARKET"):
            return candle.open

        price = order.price or candle.open
        if order.side == "BUY":
            # Gap-down scenario: open below limit → fill at open
            return min(price, candle.open) if candle.open < price else price
        else:
            return max(price, candle.open) if candle.open > price else price


class SlippageFillModel(BaseFillModel):
    """Fixed-percentage slippage model.

    Args:
        slippage_pct: Slippage fraction applied in the unfavourable direction.
                      Default 0.05% (typical taker slippage).
    """

    def __init__(self, slippage_pct: Decimal = Decimal("0.0005")) -> None:
        self._pct = slippage_pct

    def fill_price(self, order: Order, candle: CandleEvent) -> Decimal:
        base = BestPriceFillModel().fill_price(order, candle)
        if order.side == "BUY":
            return base * (1 + self._pct)
        return base * (1 - self._pct)


class VolumeAwareFillModel(BaseFillModel):
    """Slippage scales with order notional relative to candle volume.

    Models the market-impact of large orders:
      impact_pct = base_slippage + k × (order_notional / candle_volume_usdt)

    Args:
        base_slippage: Minimum slippage (default 0.02%).
        impact_factor: Scaling factor k (default 0.5).
    """

    def __init__(
        self,
        base_slippage: Decimal = Decimal("0.0002"),
        impact_factor: Decimal = Decimal("0.5"),
    ) -> None:
        self._base = base_slippage
        self._k = impact_factor

    def fill_price(self, order: Order, candle: CandleEvent) -> Decimal:
        base_price = BestPriceFillModel().fill_price(order, candle)
        candle_volume_usdt = candle.volume * candle.close

        if candle_volume_usdt > 0:
            order_notional = order.quantity * base_price
            impact = self._base + self._k * (order_notional / candle_volume_usdt)
        else:
            impact = self._base

        if order.side == "BUY":
            return base_price * (1 + impact)
        return base_price * (1 - impact)
