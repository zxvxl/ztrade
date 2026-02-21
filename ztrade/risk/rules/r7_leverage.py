"""R7: Maximum Leverage Check (最大杠杆限制).

Check:  notional_value / required_margin <= max_leverage
        equivalent: configured leverage <= max_leverage
Action: REJECT (no auto-adjustment; leverage is a strategy parameter)
"""

from decimal import Decimal

from .base import BaseRule, RiskContext, RuleOutcome, RuleResult


class R7Leverage(BaseRule):
    rule_id = "R7"

    def __init__(self, max_leverage: int = 10) -> None:
        self._max_leverage = max_leverage

    def check(self, qty: Decimal, ctx: RiskContext) -> RuleResult:
        if ctx.leverage > self._max_leverage:
            return RuleResult(
                rule_id=self.rule_id,
                outcome=RuleOutcome.REJECT,
                reason=(
                    f"Leverage {ctx.leverage}x exceeds maximum {self._max_leverage}x"
                ),
            )
        return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)
