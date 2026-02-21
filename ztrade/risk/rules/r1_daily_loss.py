"""R1: Daily Loss Circuit Breaker (当日亏损熔断).

Trigger:  account_daily_pnl / account_balance < -limit (default -5%)
Action:   REJECT + trigger HALTED state
Recovery: Automatic reset at 00:00 UTC next day
"""

from decimal import Decimal

from .base import BaseRule, RiskContext, RuleOutcome, RuleResult


class R1DailyLoss(BaseRule):
    rule_id = "R1"

    def __init__(self, limit: Decimal = Decimal("0.05")) -> None:
        self._limit = limit  # 5%

    def check(self, qty: Decimal, ctx: RiskContext) -> RuleResult:
        if ctx.account_balance <= 0:
            return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)

        loss_pct = ctx.account_daily_pnl / ctx.account_balance
        if loss_pct <= -self._limit:
            return RuleResult(
                rule_id=self.rule_id,
                outcome=RuleOutcome.REJECT,
                reason=(
                    f"Daily loss {loss_pct:.2%} exceeds limit -{self._limit:.2%}; "
                    f"circuit breaker activated"
                ),
            )
        return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)
