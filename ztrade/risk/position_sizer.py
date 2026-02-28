"""PositionSizer — risk-based position size calculator.

Formula:
    risk_amount = balance × risk_percent
    price_risk  = |entry_price - stop_loss|
    quantity    = risk_amount / price_risk

Reference: SYSTEM_ARCHITECTURE_v7.md §12.5 (PositionSizer)
"""

from __future__ import annotations

from decimal import Decimal, ROUND_DOWN
from typing import Optional


class PositionSizer:
    """Calculate optimal position size based on fixed-fractional risk.

    This computes a *suggested* quantity only.  The RiskEngine rules
    (R2-R6) may further reduce it before approval.

    Args:
        default_risk_pct: Default fraction of balance to risk per trade (e.g. 0.02 = 2%).
        min_qty_precision: Decimal places for quantity rounding (default 6).
    """

    def __init__(
        self,
        default_risk_pct: Decimal = Decimal("0.02"),
        min_qty_precision: int = 6,
    ) -> None:
        self._default_risk_pct = default_risk_pct
        self._qty_quantize = Decimal(10) ** -min_qty_precision

    def calculate(
        self,
        balance: Decimal,
        entry_price: Decimal,
        stop_loss: Optional[Decimal],
        risk_pct: Optional[Decimal] = None,
    ) -> Optional[Decimal]:
        """Calculate position size.

        Args:
            balance:     Account equity in USDT.
            entry_price: Expected entry price.
            stop_loss:   Stop-loss price.
            risk_pct:    Override default risk fraction.

        Returns:
            Suggested quantity rounded down to min precision,
            or None if the calculation is not possible (e.g. zero price risk).
        """
        pct = risk_pct if risk_pct is not None else self._default_risk_pct

        if balance <= 0 or entry_price <= 0 or stop_loss is None:
            return None

        price_risk = abs(entry_price - stop_loss)
        if price_risk <= 0:
            return None

        risk_amount = balance * pct
        qty = risk_amount / price_risk
        return qty.quantize(self._qty_quantize, rounding=ROUND_DOWN)
