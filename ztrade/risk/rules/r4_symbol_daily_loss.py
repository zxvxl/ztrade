"""R4: Single Symbol Daily Loss (单品种当日亏损).

Check:  symbol_daily_pnl / account_balance < -limit (default -3%)
Action: REJECT all open signals for this symbol
Recovery: Automatic reset at 00:00 UTC next day
"""

from decimal import Decimal

from .base import BaseRule, RiskContext, RuleOutcome, RuleResult


class R4SymbolDailyLoss(BaseRule):
    rule_id = "R4"

    def __init__(self, limit: Decimal = Decimal("0.03")) -> None:
        self._limit = limit

    def check(self, qty: Decimal, ctx: RiskContext) -> RuleResult:
        if ctx.account_balance <= 0:
            return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)

        loss_pct = ctx.symbol_daily_pnl / ctx.account_balance
        if loss_pct <= -self._limit:
            return RuleResult(
                rule_id=self.rule_id,
                outcome=RuleOutcome.REJECT,
                reason=(
                    f"Symbol {ctx.instrument_id} daily loss {loss_pct:.2%} "
                    f"exceeds limit -{self._limit:.2%}"
                ),
            )
        return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)
