"""R6: Same Direction Exposure (同向仓位上限).

Check:  same_direction_exposure / account_balance <= limit (default 50%)
Action: REDUCE quantity to fit within same-direction limit
"""

from decimal import Decimal

from .base import BaseRule, RiskContext, RuleOutcome, RuleResult


class R6SameDirection(BaseRule):
    rule_id = "R6"

    def __init__(self, limit: Decimal = Decimal("0.50")) -> None:
        self._limit = limit

    def check(self, qty: Decimal, ctx: RiskContext) -> RuleResult:
        if ctx.account_balance <= 0 or ctx.entry_price <= 0:
            return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)

        max_exposure = ctx.account_balance * self._limit
        available = max_exposure - ctx.same_direction_exposure

        if available <= 0:
            return RuleResult(
                rule_id=self.rule_id,
                outcome=RuleOutcome.REDUCE,
                adjusted_qty=Decimal(0),
                reason=(
                    f"Same-direction exposure at limit {self._limit:.2%}; "
                    f"current={ctx.same_direction_exposure:.2f}"
                ),
            )

        max_qty = available / ctx.entry_price
        if qty <= max_qty:
            return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)

        return RuleResult(
            rule_id=self.rule_id,
            outcome=RuleOutcome.REDUCE,
            adjusted_qty=max_qty,
            reason=(
                f"Same-direction limit {self._limit:.2%}; "
                f"max_qty={max_qty:.6f} (was {qty:.6f})"
            ),
        )
