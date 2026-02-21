"""Unit tests for individual risk rules R1-R8 and PositionSizer.

Each rule is tested in isolation with a hand-crafted RiskContext.
"""

from decimal import Decimal

import pytest

from ztrade.risk.position_sizer import PositionSizer
from ztrade.risk.rules import (
    R1DailyLoss, R2SingleRisk, R3SymbolPosition, R4SymbolDailyLoss,
    R5Margin, R6SameDirection, R7Leverage, R8Liquidation,
    RiskContext, RuleOutcome,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ctx(
    balance: str = "10000",
    used_margin: str = "0",
    leverage: int = 10,
    account_daily_pnl: str = "0",
    symbol_daily_pnl: str = "0",
    symbol_position_value: str = "0",
    same_direction_exposure: str = "0",
    liquidation_distance_pct: str = "1",
    entry_price: str = "100",
    instrument_id: str = "BTCUSDT",
) -> RiskContext:
    return RiskContext(
        entry_price=Decimal(entry_price),
        instrument_id=instrument_id,
        account_balance=Decimal(balance),
        used_margin=Decimal(used_margin),
        leverage=leverage,
        account_daily_pnl=Decimal(account_daily_pnl),
        symbol_daily_pnl=Decimal(symbol_daily_pnl),
        symbol_position_value=Decimal(symbol_position_value),
        same_direction_exposure=Decimal(same_direction_exposure),
        liquidation_distance_pct=Decimal(liquidation_distance_pct),
    )


QTY = Decimal("1")


# ---------------------------------------------------------------------------
# R1: Daily Loss Circuit Breaker
# ---------------------------------------------------------------------------

class TestR1:
    def test_pass_no_loss(self):
        r = R1DailyLoss()
        result = r.check(QTY, _ctx(balance="10000", account_daily_pnl="0"))
        assert result.outcome == RuleOutcome.PASS

    def test_pass_small_loss(self):
        r = R1DailyLoss(limit=Decimal("0.05"))
        # -$400 on $10000 = -4% (below 5% limit)
        result = r.check(QTY, _ctx(account_daily_pnl="-400"))
        assert result.outcome == RuleOutcome.PASS

    def test_reject_at_limit(self):
        r = R1DailyLoss(limit=Decimal("0.05"))
        # -$500 on $10000 = -5% (exactly at limit → REJECT)
        result = r.check(QTY, _ctx(account_daily_pnl="-500"))
        assert result.outcome == RuleOutcome.REJECT
        assert "R1" in result.rule_id

    def test_reject_exceeds_limit(self):
        r = R1DailyLoss(limit=Decimal("0.05"))
        result = r.check(QTY, _ctx(account_daily_pnl="-600"))
        assert result.outcome == RuleOutcome.REJECT

    def test_zero_balance_passes(self):
        r = R1DailyLoss()
        result = r.check(QTY, _ctx(balance="0"))
        assert result.outcome == RuleOutcome.PASS


# ---------------------------------------------------------------------------
# R2: Single Trade Risk Limit
# ---------------------------------------------------------------------------

class TestR2:
    def test_pass_within_limit(self):
        r = R2SingleRisk(limit=Decimal("0.02"))
        # balance=10000, entry=100, SL=95 → price_risk=5 → max_qty=200/5=40
        result = r.check(Decimal("40"), _ctx(), stop_loss=Decimal("95"))
        assert result.outcome == RuleOutcome.PASS

    def test_reduce_exceeds_limit(self):
        r = R2SingleRisk(limit=Decimal("0.02"))
        # balance=10000, entry=100, SL=95 → max_qty=40
        result = r.check(Decimal("100"), _ctx(), stop_loss=Decimal("95"))
        assert result.outcome == RuleOutcome.REDUCE
        assert result.adjusted_qty == Decimal("40")

    def test_pass_when_no_stop_loss(self):
        r = R2SingleRisk()
        result = r.check(QTY, _ctx())  # no stop_loss provided
        assert result.outcome == RuleOutcome.PASS

    def test_pass_when_zero_price_risk(self):
        r = R2SingleRisk()
        result = r.check(QTY, _ctx(entry_price="100"), stop_loss=Decimal("100"))
        assert result.outcome == RuleOutcome.PASS


# ---------------------------------------------------------------------------
# R3: Symbol Position Limit
# ---------------------------------------------------------------------------

class TestR3:
    def test_pass_no_existing_position(self):
        r = R3SymbolPosition(limit=Decimal("0.30"))
        # balance=10000, limit=30%=3000, entry=100 → max_qty=30
        result = r.check(Decimal("10"), _ctx())
        assert result.outcome == RuleOutcome.PASS

    def test_reduce_exceeds_limit(self):
        r = R3SymbolPosition(limit=Decimal("0.30"))
        # balance=10000, limit=3000, entry=100 → max_qty=30; asking 50
        result = r.check(Decimal("50"), _ctx())
        assert result.outcome == RuleOutcome.REDUCE
        assert result.adjusted_qty == Decimal("30")

    def test_reduce_with_existing_position(self):
        r = R3SymbolPosition(limit=Decimal("0.30"))
        # balance=10000, limit=3000, existing=2000, available=1000, entry=100 → max_qty=10
        result = r.check(Decimal("50"), _ctx(symbol_position_value="2000"))
        assert result.outcome == RuleOutcome.REDUCE
        assert result.adjusted_qty == Decimal("10")

    def test_reduce_at_limit(self):
        r = R3SymbolPosition(limit=Decimal("0.30"))
        # already at limit
        result = r.check(Decimal("1"), _ctx(symbol_position_value="3000"))
        assert result.outcome == RuleOutcome.REDUCE
        assert result.adjusted_qty == Decimal("0")


# ---------------------------------------------------------------------------
# R4: Symbol Daily Loss
# ---------------------------------------------------------------------------

class TestR4:
    def test_pass_no_loss(self):
        r = R4SymbolDailyLoss(limit=Decimal("0.03"))
        result = r.check(QTY, _ctx(symbol_daily_pnl="0"))
        assert result.outcome == RuleOutcome.PASS

    def test_pass_within_limit(self):
        r = R4SymbolDailyLoss(limit=Decimal("0.03"))
        result = r.check(QTY, _ctx(symbol_daily_pnl="-200"))  # -2% of 10000
        assert result.outcome == RuleOutcome.PASS

    def test_reject_exceeds_limit(self):
        r = R4SymbolDailyLoss(limit=Decimal("0.03"))
        result = r.check(QTY, _ctx(symbol_daily_pnl="-350"))  # -3.5% of 10000
        assert result.outcome == RuleOutcome.REJECT
        assert "BTCUSDT" in result.reason


# ---------------------------------------------------------------------------
# R5: Total Margin Limit
# ---------------------------------------------------------------------------

class TestR5:
    def test_pass_within_limit(self):
        r = R5Margin(limit=Decimal("0.80"))
        # balance=10000, used_margin=0, limit=8000, entry=100, leverage=10
        # margin_per_unit=10, max_qty=800; asking 100
        result = r.check(Decimal("100"), _ctx())
        assert result.outcome == RuleOutcome.PASS

    def test_reduce_exceeds_limit(self):
        r = R5Margin(limit=Decimal("0.80"))
        # balance=10000, used_margin=7000, limit=8000, available=1000
        # margin_per_unit=100/10=10, max_qty=100; asking 200
        result = r.check(Decimal("200"), _ctx(used_margin="7000"))
        assert result.outcome == RuleOutcome.REDUCE
        assert result.adjusted_qty == Decimal("100")

    def test_reduce_fully_utilized(self):
        r = R5Margin(limit=Decimal("0.80"))
        result = r.check(Decimal("1"), _ctx(used_margin="8000"))
        assert result.outcome == RuleOutcome.REDUCE
        assert result.adjusted_qty == Decimal("0")


# ---------------------------------------------------------------------------
# R6: Same Direction Exposure
# ---------------------------------------------------------------------------

class TestR6:
    def test_pass_no_exposure(self):
        r = R6SameDirection(limit=Decimal("0.50"))
        result = r.check(Decimal("10"), _ctx())
        assert result.outcome == RuleOutcome.PASS

    def test_reduce_exceeds_limit(self):
        r = R6SameDirection(limit=Decimal("0.50"))
        # balance=10000, limit=5000, existing=4500, available=500, entry=100 → max_qty=5
        result = r.check(Decimal("20"), _ctx(same_direction_exposure="4500"))
        assert result.outcome == RuleOutcome.REDUCE
        assert result.adjusted_qty == Decimal("5")

    def test_reduce_at_limit(self):
        r = R6SameDirection(limit=Decimal("0.50"))
        result = r.check(Decimal("1"), _ctx(same_direction_exposure="5000"))
        assert result.outcome == RuleOutcome.REDUCE
        assert result.adjusted_qty == Decimal("0")


# ---------------------------------------------------------------------------
# R7: Maximum Leverage
# ---------------------------------------------------------------------------

class TestR7:
    def test_pass_at_max(self):
        r = R7Leverage(max_leverage=10)
        result = r.check(QTY, _ctx(leverage=10))
        assert result.outcome == RuleOutcome.PASS

    def test_pass_below_max(self):
        r = R7Leverage(max_leverage=10)
        result = r.check(QTY, _ctx(leverage=5))
        assert result.outcome == RuleOutcome.PASS

    def test_reject_exceeds_max(self):
        r = R7Leverage(max_leverage=10)
        result = r.check(QTY, _ctx(leverage=11))
        assert result.outcome == RuleOutcome.REJECT
        assert "11x" in result.reason


# ---------------------------------------------------------------------------
# R8: Liquidation Distance Warning
# ---------------------------------------------------------------------------

class TestR8:
    def test_pass_safe_distance(self):
        r = R8Liquidation(warning_threshold=Decimal("0.20"))
        result = r.check(QTY, _ctx(liquidation_distance_pct="0.50"))
        assert result.outcome == RuleOutcome.PASS

    def test_alert_below_threshold(self):
        r = R8Liquidation(warning_threshold=Decimal("0.20"))
        result = r.check(QTY, _ctx(liquidation_distance_pct="0.10"))
        assert result.outcome == RuleOutcome.ALERT

    def test_alert_at_threshold(self):
        r = R8Liquidation(warning_threshold=Decimal("0.20"))
        result = r.check(QTY, _ctx(liquidation_distance_pct="0.19"))
        assert result.outcome == RuleOutcome.ALERT


# ---------------------------------------------------------------------------
# PositionSizer
# ---------------------------------------------------------------------------

class TestPositionSizer:
    def test_basic_calculation(self):
        sizer = PositionSizer(default_risk_pct=Decimal("0.02"))
        # balance=10000, entry=100, SL=95 → risk_amount=200, price_risk=5, qty=40
        qty = sizer.calculate(
            balance=Decimal("10000"),
            entry_price=Decimal("100"),
            stop_loss=Decimal("95"),
        )
        assert qty == Decimal("40")

    def test_override_risk_pct(self):
        sizer = PositionSizer(default_risk_pct=Decimal("0.02"))
        qty = sizer.calculate(
            balance=Decimal("10000"),
            entry_price=Decimal("100"),
            stop_loss=Decimal("95"),
            risk_pct=Decimal("0.01"),
        )
        assert qty == Decimal("20")

    def test_zero_balance_returns_none(self):
        sizer = PositionSizer()
        result = sizer.calculate(
            balance=Decimal("0"),
            entry_price=Decimal("100"),
            stop_loss=Decimal("95"),
        )
        assert result is None

    def test_zero_price_risk_returns_none(self):
        sizer = PositionSizer()
        result = sizer.calculate(
            balance=Decimal("10000"),
            entry_price=Decimal("100"),
            stop_loss=Decimal("100"),
        )
        assert result is None

    def test_quantity_rounds_down(self):
        sizer = PositionSizer(default_risk_pct=Decimal("0.01"), min_qty_precision=2)
        # balance=10000, entry=100, SL=97 → price_risk=3 → qty=33.333...
        qty = sizer.calculate(
            balance=Decimal("10000"),
            entry_price=Decimal("100"),
            stop_loss=Decimal("97"),
        )
        assert qty == Decimal("33.33")
