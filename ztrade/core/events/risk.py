"""Risk event definitions.

Ref: ADR-018
"""

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from .market import SignalEvent


class RiskDecision(str, Enum):
    APPROVED = "APPROVED"
    DENIED = "DENIED"
    REDUCED = "REDUCED"


@dataclass(frozen=True)
class RiskSnapshot:
    """Point-in-time snapshot of risk metrics."""

    account_daily_pnl_pct: Decimal
    symbol_daily_pnl_pct: Decimal
    margin_usage_pct: Decimal
    same_direction_pct: Decimal
    liquidation_distance_pct: Decimal


@dataclass(frozen=True)
class RiskDecisionEvent:
    """Risk engine decision on a signal."""

    event_id: str
    signal_event: SignalEvent
    decision: RiskDecision
    triggered_rules: tuple  # tuple of str rule ids
    original_quantity: Decimal
    adjusted_quantity: Decimal  # Same as original if not adjusted
    reason: str
    risk_snapshot: RiskSnapshot
    ts_event: int
