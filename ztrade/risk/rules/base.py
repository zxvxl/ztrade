"""Base types for risk rules.

Each rule receives a RiskContext and returns a RuleResult.
Rules are stateless; all state comes from RiskContext.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Optional


class RuleOutcome(str, Enum):
    PASS = "PASS"       # No adjustment needed
    REDUCE = "REDUCE"   # Reduce quantity (approved with adjustment)
    REJECT = "REJECT"   # Signal rejected outright
    ALERT = "ALERT"     # Informational only, does not block


@dataclass
class RuleResult:
    rule_id: str
    outcome: RuleOutcome
    adjusted_qty: Optional[Decimal] = None  # Only set when outcome == REDUCE
    reason: str = ""


@dataclass
class RiskContext:
    """Snapshot of portfolio state needed for rule evaluation.

    Built by RiskEngine from Cache/Portfolio before invoking rules.
    All monetary values are in USDT.
    """

    # Market context
    entry_price: Decimal         # Current close price (approximate entry)
    instrument_id: str

    # Account state
    account_balance: Decimal     # Total account equity in USDT
    used_margin: Decimal         # Currently used margin in USDT
    leverage: int                # Configured leverage for instrument

    # PnL tracking
    account_daily_pnl: Decimal        # Realized PnL today (account level)
    symbol_daily_pnl: Decimal         # Realized PnL today (this symbol only)

    # Position state
    symbol_position_value: Decimal    # Notional value of existing position in symbol
    same_direction_exposure: Decimal  # Sum of notional for same-direction positions

    # Liquidation monitoring (for R8)
    liquidation_distance_pct: Decimal = Decimal(1)  # 1 = 100% distance (safe)

    # Optional: signal's suggested quantity (before any risk adjustment)
    signal_qty: Optional[Decimal] = None

    # Strategy that generated the signal
    strategy_id: str = ""


class BaseRule:
    """Abstract base for risk rules."""

    rule_id: str = ""

    def check(self, qty: Decimal, ctx: RiskContext) -> RuleResult:
        raise NotImplementedError
