"""R9: Strategy-Level Exposure Limit (策略级持仓上限).

Check:  Single strategy's total position notional / balance <= limit (default 30%)
Action: REJECT if strategy already at limit; REDUCE quantity to stay within limit
"""

from decimal import Decimal

from .base import BaseRule, RiskContext, RuleOutcome, RuleResult


class R9StrategyExposure(BaseRule):
    rule_id = "R9"

    def __init__(self, limit: Decimal = Decimal("0.30"), enabled: bool = False) -> None:
        self._limit = limit
        self._enabled = enabled
        # {strategy_id: Decimal(notional)} — updated externally via update_exposure()
        self._strategy_exposure: dict[str, Decimal] = {}

    def update_exposure(self, exposure_map: dict[str, Decimal]) -> None:
        """Update strategy exposure snapshot (called by RiskEngine before check)."""
        self._strategy_exposure = exposure_map

    def check(self, qty: Decimal, ctx: RiskContext) -> RuleResult:
        if not self._enabled:
            return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)

        if ctx.account_balance <= 0 or ctx.entry_price <= 0:
            return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)

        strategy_id = ctx.strategy_id
        if not strategy_id:
            return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)

        current_exposure = self._strategy_exposure.get(strategy_id, Decimal(0))
        max_exposure = ctx.account_balance * self._limit
        available = max_exposure - current_exposure

        if available <= 0:
            return RuleResult(
                rule_id=self.rule_id,
                outcome=RuleOutcome.REJECT,
                reason=(
                    f"Strategy '{strategy_id}' exposure {current_exposure:.2f} "
                    f"already at limit {self._limit:.2%} of balance"
                ),
            )

        new_notional = qty * ctx.entry_price
        if new_notional <= available:
            return RuleResult(rule_id=self.rule_id, outcome=RuleOutcome.PASS)

        max_qty = available / ctx.entry_price
        return RuleResult(
            rule_id=self.rule_id,
            outcome=RuleOutcome.REDUCE,
            adjusted_qty=max_qty,
            reason=(
                f"Strategy '{strategy_id}' exposure limit {self._limit:.2%}; "
                f"max_qty={max_qty:.6f} (was {qty:.6f})"
            ),
        )
