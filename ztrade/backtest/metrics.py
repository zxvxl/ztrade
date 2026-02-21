"""Performance metrics calculator for backtest results.

Metrics computed:
  - Total return (%)
  - Sharpe ratio (annualized, daily returns)
  - Sortino ratio (annualized, downside deviation)
  - Calmar ratio (annual return / max drawdown)
  - Max drawdown (%)
  - Win rate (%)
  - Profit factor (gross_profit / gross_loss)
  - Signal rejection rate
  - Number of trades

Reference: SYSTEM_ARCHITECTURE_v7.md §13 (Backtest)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional


@dataclass
class TradeRecord:
    """Record of a completed round-trip trade."""

    instrument_id: str
    strategy_id: str
    side: str              # "LONG" / "SHORT"
    entry_price: Decimal
    exit_price: Decimal
    quantity: Decimal
    commission: Decimal
    entry_ts: int          # ms epoch
    exit_ts: int           # ms epoch

    @property
    def pnl(self) -> Decimal:
        """Net PnL after commission."""
        if self.side == "LONG":
            gross = (self.exit_price - self.entry_price) * self.quantity
        else:
            gross = (self.entry_price - self.exit_price) * self.quantity
        return gross - self.commission

    @property
    def is_win(self) -> bool:
        return self.pnl > 0


@dataclass
class BacktestResult:
    """Full backtest output."""

    # Equity curve: list of (timestamp_ms, equity_value)
    equity_curve: list[tuple[int, Decimal]] = field(default_factory=list)
    trades: list[TradeRecord] = field(default_factory=list)

    # Signal statistics
    total_signals: int = 0
    approved_signals: int = 0
    rejected_signals: int = 0

    # Computed metrics (populated by MetricsCalculator)
    initial_equity: Decimal = Decimal(0)
    final_equity: Decimal = Decimal(0)
    total_return_pct: Decimal = Decimal(0)
    max_drawdown_pct: Decimal = Decimal(0)
    sharpe_ratio: Optional[float] = None
    sortino_ratio: Optional[float] = None
    calmar_ratio: Optional[float] = None
    win_rate_pct: Decimal = Decimal(0)
    profit_factor: Optional[Decimal] = None
    signal_rejection_rate_pct: Decimal = Decimal(0)
    num_trades: int = 0


class MetricsCalculator:
    """Computes performance metrics from an equity curve and trade list.

    Args:
        risk_free_rate: Annualized risk-free rate (default 0).
        trading_days_per_year: Used for annualization (default 252).
        bars_per_day: Number of bars per trading day (default 1440 for 1m bars).
    """

    def __init__(
        self,
        risk_free_rate: float = 0.0,
        trading_days_per_year: int = 252,
        bars_per_day: int = 1440,
    ) -> None:
        self._rfr = risk_free_rate
        self._tpy = trading_days_per_year
        self._bpd = bars_per_day

    def compute(self, result: BacktestResult) -> BacktestResult:
        """Populate all metric fields in result and return it."""
        if not result.equity_curve:
            return result

        equities = [float(v) for _, v in result.equity_curve]
        result.initial_equity = result.equity_curve[0][1]
        result.final_equity = result.equity_curve[-1][1]
        result.num_trades = len(result.trades)

        # Total return
        if result.initial_equity > 0:
            ret = (result.final_equity - result.initial_equity) / result.initial_equity
            result.total_return_pct = ret * 100

        # Max drawdown
        result.max_drawdown_pct = Decimal(str(self._max_drawdown(equities) * 100))

        # Returns series (bar-level)
        returns = self._returns(equities)
        if len(returns) > 1:
            result.sharpe_ratio = self._sharpe(returns)
            result.sortino_ratio = self._sortino(returns)
        else:
            result.sharpe_ratio = None
            result.sortino_ratio = None

        # Calmar
        max_dd = float(result.max_drawdown_pct) / 100
        if max_dd > 0 and result.initial_equity > 0:
            bars = len(equities)
            years = bars / (self._bpd * self._tpy)
            # Need at least ~1 day of data to meaningfully annualize
            if years >= 1 / self._tpy:
                try:
                    ratio = float(result.final_equity / result.initial_equity)
                    annual_ret = ratio ** (1 / years) - 1
                    result.calmar_ratio = annual_ret / max_dd
                except (OverflowError, ZeroDivisionError):
                    result.calmar_ratio = None
            else:
                result.calmar_ratio = None
        else:
            result.calmar_ratio = None

        # Trade metrics
        if result.trades:
            wins = [t for t in result.trades if t.is_win]
            result.win_rate_pct = Decimal(str(len(wins) / len(result.trades) * 100))

            gross_profit = sum(t.pnl for t in result.trades if t.pnl > 0) or Decimal(0)
            gross_loss = abs(sum(t.pnl for t in result.trades if t.pnl < 0)) or Decimal(0)
            result.profit_factor = (
                gross_profit / gross_loss if gross_loss > 0 else None
            )

        # Signal rejection rate
        if result.total_signals > 0:
            result.signal_rejection_rate_pct = Decimal(
                str(result.rejected_signals / result.total_signals * 100)
            )

        return result

    # ---- Statistical helpers -----------------------------------------------

    @staticmethod
    def _returns(equities: list[float]) -> list[float]:
        """Bar-level log returns."""
        rets = []
        for i in range(1, len(equities)):
            if equities[i - 1] > 0:
                rets.append(math.log(equities[i] / equities[i - 1]))
        return rets

    def _sharpe(self, returns: list[float]) -> Optional[float]:
        n = len(returns)
        if n < 2:
            return None
        mean = sum(returns) / n
        variance = sum((r - mean) ** 2 for r in returns) / (n - 1)
        std = math.sqrt(variance)
        if std == 0:
            return None
        bars_per_year = self._bpd * self._tpy
        rfr_per_bar = self._rfr / bars_per_year
        return (mean - rfr_per_bar) / std * math.sqrt(bars_per_year)

    def _sortino(self, returns: list[float]) -> Optional[float]:
        n = len(returns)
        if n < 2:
            return None
        mean = sum(returns) / n
        bars_per_year = self._bpd * self._tpy
        rfr_per_bar = self._rfr / bars_per_year
        downside = [min(0.0, r - rfr_per_bar) for r in returns]
        downside_variance = sum(r ** 2 for r in downside) / max(n - 1, 1)
        downside_std = math.sqrt(downside_variance)
        if downside_std == 0:
            return None
        return (mean - rfr_per_bar) / downside_std * math.sqrt(bars_per_year)

    @staticmethod
    def _max_drawdown(equities: list[float]) -> float:
        """Maximum peak-to-trough drawdown as a fraction (0.0 – 1.0)."""
        peak = equities[0]
        max_dd = 0.0
        for v in equities:
            if v > peak:
                peak = v
            dd = (peak - v) / peak if peak > 0 else 0.0
            if dd > max_dd:
                max_dd = dd
        return max_dd
