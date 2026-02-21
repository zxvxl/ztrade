"""R3: Single Symbol Position Limit (单品种仓位上限).

Check:  (current_position_value + new_qty × entry_price) / balance <= limit (default 30%)
Action: REDUCE quantity so total stays within limit
"""

from decimal import Decimal

from .base import BaseRule, RiskContext, RuleOutcome, RuleResult


class R3SymbolPosition(BaseRule):
    rule_id = "R3"

    def __init__(self, limit: Decimal = Decimal("0.30")) -> None:
        self._limit = limit

    def check(self, qty: Decimal, ctx: RiskContext) -> RuleResult:
        if ctx.account_balance <= 0 or ctx.entry_price <= 0:
            return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)

        max_position_value = ctx.account_balance * self._limit
        available = max_position_value - ctx.symbol_position_value

        if available <= 0:
            return RuleResult(
                rule_id=self.rule_id,
                outcome=RuleOutcome.REDUCE,
                adjusted_qty=Decimal(0),
                reason=(
                    f"Symbol position already at limit {self._limit:.2%}; "
                    f"current={ctx.symbol_position_value:.2f}"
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
                f"Symbol position limit {self._limit:.2%}; "
                f"max_qty={max_qty:.6f} (was {qty:.6f})"
            ),
        )
