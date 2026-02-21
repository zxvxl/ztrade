"""R5: Total Margin Utilization (总保证金上限).

Check:  (used_margin + new_margin) / account_balance <= limit (default 80%)
        new_margin = qty × entry_price / leverage
Action: REDUCE quantity to fit within margin limit
"""

from decimal import Decimal

from .base import BaseRule, RiskContext, RuleOutcome, RuleResult


class R5Margin(BaseRule):
    rule_id = "R5"

    def __init__(self, limit: Decimal = Decimal("0.80")) -> None:
        self._limit = limit

    def check(self, qty: Decimal, ctx: RiskContext) -> RuleResult:
        if ctx.account_balance <= 0 or ctx.entry_price <= 0 or ctx.leverage <= 0:
            return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)

        max_total_margin = ctx.account_balance * self._limit
        available_margin = max_total_margin - ctx.used_margin

        if available_margin <= 0:
            return RuleResult(
                rule_id=self.rule_id,
                outcome=RuleOutcome.REDUCE,
                adjusted_qty=Decimal(0),
                reason=(
                    f"Margin fully utilized; used={ctx.used_margin:.2f}, "
                    f"limit={max_total_margin:.2f}"
                ),
            )

        # new_margin_per_unit = entry_price / leverage
        margin_per_unit = ctx.entry_price / Decimal(ctx.leverage)
        max_qty = available_margin / margin_per_unit

        if qty <= max_qty:
            return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)

        return RuleResult(
            rule_id=self.rule_id,
            outcome=RuleOutcome.REDUCE,
            adjusted_qty=max_qty,
            reason=(
                f"Margin limit {self._limit:.2%}; "
                f"max_qty={max_qty:.6f} (was {qty:.6f})"
            ),
        )
