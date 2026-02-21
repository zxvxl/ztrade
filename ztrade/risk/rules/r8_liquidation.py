"""R8: Liquidation Distance Warning (清算距离预警).

Check:  liquidation_distance_pct < warning_threshold (default 20%)
Action: ALERT only — does NOT block the trade
"""

from decimal import Decimal

from .base import BaseRule, RiskContext, RuleOutcome, RuleResult


class R8Liquidation(BaseRule):
    rule_id = "R8"

    def __init__(self, warning_threshold: Decimal = Decimal("0.20")) -> None:
        self._threshold = warning_threshold

    def check(self, qty: Decimal, ctx: RiskContext) -> RuleResult:
        if ctx.liquidation_distance_pct < self._threshold:
            return RuleResult(
                rule_id=self.rule_id,
                outcome=RuleOutcome.ALERT,
                reason=(
                    f"Liquidation distance {ctx.liquidation_distance_pct:.2%} "
                    f"below warning threshold {self._threshold:.2%}"
                ),
            )
        return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)
