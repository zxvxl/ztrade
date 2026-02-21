"""Fee models for backtest simulation.

Reference: SYSTEM_ARCHITECTURE_v7.md §13 (Backtest)

Binance-style default rates:
  Maker (limit order, not crossing): 0.02%
  Taker (market / crossing limit):   0.04%
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from decimal import Decimal

from ztrade.core.entities.order import Order


class BaseFeeModel(ABC):
    """Abstract fee model."""

    @abstractmethod
    def commission(self, order: Order, fill_qty: Decimal, fill_px: Decimal) -> Decimal:
        """Return commission for a fill."""


class ZeroFeeModel(BaseFeeModel):
    """No fees (useful for isolating strategy logic)."""

    def commission(self, order: Order, fill_qty: Decimal, fill_px: Decimal) -> Decimal:
        return Decimal(0)


class MakerTakerFeeModel(BaseFeeModel):
    """Maker/taker fee model.

    - LIMIT orders that rest on the book: maker rate.
    - MARKET / STOP_MARKET / crossing orders: taker rate.

    Args:
        maker_rate: Maker fee fraction (default 0.02%).
        taker_rate: Taker fee fraction (default 0.04%).
    """

    def __init__(
        self,
        maker_rate: Decimal = Decimal("0.0002"),
        taker_rate: Decimal = Decimal("0.0004"),
    ) -> None:
        self._maker = maker_rate
        self._taker = taker_rate

    def commission(self, order: Order, fill_qty: Decimal, fill_px: Decimal) -> Decimal:
        notional = fill_qty * fill_px
        if order.order_type == "LIMIT":
            return notional * self._maker
        return notional * self._taker


class TieredFeeModel(BaseFeeModel):
    """Volume-tiered fee model.

    Args:
        tiers: List of (monthly_volume_usdt, maker_rate, taker_rate).
        current_volume_usdt: Current 30-day trading volume (for tier lookup).
    """

    # Default Binance VIP0 tiers (illustrative)
    DEFAULT_TIERS = [
        (Decimal(0),          Decimal("0.0002"), Decimal("0.0004")),
        (Decimal("1000000"),  Decimal("0.00016"), Decimal("0.00036")),
        (Decimal("5000000"),  Decimal("0.00012"), Decimal("0.00032")),
        (Decimal("20000000"), Decimal("0.0001"),  Decimal("0.0003")),
    ]

    def __init__(
        self,
        tiers=None,
        current_volume_usdt: Decimal = Decimal(0),
    ) -> None:
        self._tiers = tiers or self.DEFAULT_TIERS
        self._volume = current_volume_usdt
        self._maker, self._taker = self._lookup(self._volume)

    def _lookup(self, volume: Decimal):
        maker, taker = self._tiers[0][1], self._tiers[0][2]
        for min_vol, m, t in self._tiers:
            if volume >= min_vol:
                maker, taker = m, t
        return maker, taker

    def commission(self, order: Order, fill_qty: Decimal, fill_px: Decimal) -> Decimal:
        notional = fill_qty * fill_px
        if order.order_type == "LIMIT":
            return notional * self._maker
        return notional * self._taker
