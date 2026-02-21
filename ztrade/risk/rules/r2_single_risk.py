"""R2: Single Trade Risk Limit (单笔风险上限).

Check:    position_risk / account_balance <= limit (default 2%)
          position_risk = qty × |entry_price - stop_loss|
Action:   REDUCE quantity to fit within limit
"""

from decimal import Decimal
from typing import Optional

from .base import BaseRule, RiskContext, RuleOutcome, RuleResult


class R2SingleRisk(BaseRule):
    rule_id = "R2"

    def __init__(
        self,
        limit: Decimal = Decimal("0.02"),
        stop_loss: Optional[Decimal] = None,
    ) -> None:
        self._limit = limit
        self._stop_loss = stop_loss

    def check(
        self,
        qty: Decimal,
        ctx: RiskContext,
        stop_loss: Optional[Decimal] = None,
    ) -> RuleResult:
        sl = stop_loss or self._stop_loss
        if sl is None or ctx.account_balance <= 0 or ctx.entry_price <= 0:
            return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)

        price_risk = abs(ctx.entry_price - sl)
        if price_risk <= 0:
            return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)

        max_risk_amount = ctx.account_balance * self._limit
        max_qty = max_risk_amount / price_risk

        if qty <= max_qty:
            return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)

        return RuleResult(
            rule_id=self.rule_id,
            outcome=RuleOutcome.REDUCE,
            adjusted_qty=max_qty,
            reason=(
                f"Single trade risk limit {self._limit:.2%}; "
                f"max_qty={max_qty:.6f} (was {qty:.6f})"
            ),
        )
