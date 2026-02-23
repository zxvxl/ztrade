"""Instrument entity — contract/asset specification.

Reference: SYSTEM_ARCHITECTURE_v7.md §4.3 (Instrument)

Frozen dataclass that holds the exchange-level specification for a
trading instrument.  Used by ExecutionEngine / RiskEngine to align
quantities and prices before order submission.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN


@dataclass(frozen=True)
class Instrument:
    """Immutable trading instrument specification.

    Attributes:
        instrument_id: Exchange symbol, e.g. ``"BTC-USDT"``.
        tick_size:     Minimum price increment (e.g. ``Decimal("0.1")``).
        lot_size:      Minimum order quantity (e.g. ``Decimal("0.001")``).
        contract_size: Contract multiplier (e.g. ``Decimal("0.01")`` for BTC).
        max_leverage:  Maximum leverage permitted by the exchange.
    """

    instrument_id: str
    tick_size: Decimal
    lot_size: Decimal
    contract_size: Decimal
    max_leverage: int

    def align_price(self, price: Decimal) -> Decimal:
        """Round price DOWN to the nearest tick_size."""
        return (price / self.tick_size).to_integral_value(rounding=ROUND_DOWN) * self.tick_size

    def align_quantity(self, qty: Decimal) -> Decimal:
        """Round quantity DOWN to the nearest lot_size."""
        return (qty / self.lot_size).to_integral_value(rounding=ROUND_DOWN) * self.lot_size
