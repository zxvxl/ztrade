"""Position entity with event sourcing apply() method.

Ref: ADR-018 §6 (Position)
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from enum import Enum
from typing import Optional


class PositionSide(str, Enum):
    LONG = "LONG"
    SHORT = "SHORT"


class Position:
    """Position entity — state is driven by applying OrderFilled events.

    All price and quantity fields use Decimal. Never float.
    """

    def __init__(self, instrument_id: str, strategy_id: str, opening_fill, signal_id: Optional[str] = None) -> None:
        self._position_id: str = str(uuid.uuid4())
        self._instrument_id: str = instrument_id
        self._strategy_id: str = strategy_id
        self._signal_id: Optional[str] = signal_id  # Track which signal opened this position
        self._fills: list = []
        self._seen_fill_ids: set[str] = set()  # idempotency guard
        self._quantity: Decimal = Decimal(0)
        self._avg_entry_price: Decimal = Decimal(0)
        self._total_cost: Decimal = Decimal(0)
        self._realized_pnl: Decimal = Decimal(0)
        self._is_closed: bool = False
        # Determine side from first fill
        self._side: PositionSide = (
            PositionSide.LONG if opening_fill.order_side == "BUY"
            else PositionSide.SHORT
        )
        self.apply(opening_fill)

    # -- apply -----------------------------------------------------------------

    def apply(self, fill) -> None:  # fill: OrderFilled
        """Apply a fill event to update position state.

        Idempotent: duplicate fills (same event_id) are silently ignored.
        """
        fill_id = getattr(fill, 'event_id', None)
        if fill_id is not None:
            if fill_id in self._seen_fill_ids:
                return  # already applied
            self._seen_fill_ids.add(fill_id)
        self._fills.append(fill)
        is_same_direction = (
            (self._side == PositionSide.LONG and fill.order_side == "BUY")
            or (self._side == PositionSide.SHORT and fill.order_side == "SELL")
        )
        if is_same_direction:
            # Increase position: update average entry price
            self._total_cost += fill.last_qty * fill.last_px
            self._quantity += fill.last_qty
            self._avg_entry_price = self._total_cost / self._quantity
        else:
            # Decrease / close position: calculate realized PnL
            close_qty = min(fill.last_qty, self._quantity)
            if self._side == PositionSide.LONG:
                pnl = (fill.last_px - self._avg_entry_price) * close_qty
            else:
                pnl = (self._avg_entry_price - fill.last_px) * close_qty
            self._realized_pnl += pnl - fill.commission

            # Adjust cost basis
            cost_reduction = self._avg_entry_price * close_qty
            self._total_cost -= cost_reduction
            self._quantity -= close_qty

            if self._quantity <= Decimal(0):
                self._quantity = Decimal(0)
                self._is_closed = True

    def calc_unrealized_pnl(self, current_price: Decimal) -> Decimal:
        """Calculate unrealized PnL at a given market price."""
        if self._is_closed or self._quantity == 0:
            return Decimal(0)
        if self._side == PositionSide.LONG:
            return (current_price - self._avg_entry_price) * self._quantity
        else:
            return (self._avg_entry_price - current_price) * self._quantity

    @classmethod
    def from_events(
        cls,
        instrument_id: str,
        strategy_id: str,
        fills: list,
        signal_id: Optional[str] = None,
    ) -> Optional["Position"]:
        """Rebuild position from fill event sequence (event sourcing recovery)."""
        if not fills:
            return None
        # Try to get signal_id from first fill if not provided
        if signal_id is None and fills:
            signal_id = getattr(fills[0], 'signal_id', None)
        pos = cls(instrument_id, strategy_id, fills[0], signal_id=signal_id)
        for fill in fills[1:]:
            pos.apply(fill)
        return pos

    # -- properties ------------------------------------------------------------

    @property
    def position_id(self) -> str:
        return self._position_id

    @property
    def instrument_id(self) -> str:
        return self._instrument_id

    @property
    def strategy_id(self) -> str:
        return self._strategy_id

    @property
    def side(self) -> PositionSide:
        return self._side

    @property
    def quantity(self) -> Decimal:
        return self._quantity

    @property
    def avg_entry_price(self) -> Decimal:
        return self._avg_entry_price

    @property
    def realized_pnl(self) -> Decimal:
        return self._realized_pnl

    @property
    def is_closed(self) -> bool:
        return self._is_closed

    @property
    def fills(self) -> list:
        return list(self._fills)

    @property
    def signal_id(self) -> Optional[str]:
        return self._signal_id

    def __repr__(self) -> str:
        return (
            f"Position(id={self._position_id[:8]}..., "
            f"{self._instrument_id}, "
            f"side={self._side.value}, "
            f"qty={self._quantity}, "
            f"avg_entry={self._avg_entry_price}, "
            f"rpnl={self._realized_pnl})"
        )
