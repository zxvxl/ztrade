"""WebAPI Pydantic schemas — request and response models."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Optional
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Node / System
# ---------------------------------------------------------------------------

class ConnectionSnapshot(BaseModel):
    market_ws: str
    private_ws: str
    redis: str


class NodeStatus(BaseModel):
    exchange: str
    state: str           # RUNNING / STOPPED / DEGRADED / STARTING / FAILED
    mode: str            # live / paper
    connections: ConnectionSnapshot
    heartbeat_ago_s: Optional[float] = None  # seconds since last heartbeat
    symbols: list[str] = Field(default_factory=list)  # subscribed instruments
    uptime_s: Optional[float] = None  # seconds since node started


class CommandRequest(BaseModel):
    type: str            # SHUTDOWN / RESTART / PAUSE / RESUME / PING
    request_id: Optional[str] = None


class CommandResponse(BaseModel):
    accepted: bool
    message: str


# ---------------------------------------------------------------------------
# Position / Order
# ---------------------------------------------------------------------------

class PositionOut(BaseModel):
    instrument_id: str
    strategy_id: str
    side: str            # LONG / SHORT
    quantity: Decimal
    avg_entry_price: Decimal
    unrealized_pnl: Decimal
    stop_loss: Optional[Decimal] = None


class OrderOut(BaseModel):
    client_order_id: str
    instrument_id: str
    strategy_id: str
    order_type: str      # MARKET / LIMIT / STOP_MARKET
    side: str            # BUY / SELL
    quantity: Decimal
    price: Optional[Decimal] = None
    status: str          # ACCEPTED / FILLED / CANCELLED / REJECTED
    ts_event: int


# ---------------------------------------------------------------------------
# Risk
# ---------------------------------------------------------------------------

class RuleStatus(BaseModel):
    rule_id: str
    name: str
    status: str          # PASS / WARN / FAIL
    current_value: Optional[str] = None
    limit: Optional[str] = None


class RiskStatus(BaseModel):
    engine_state: str    # READY / HALTED
    rules: list[RuleStatus]
    daily_pnl_pct: float
    margin_usage_pct: float


# ---------------------------------------------------------------------------
# Portfolio
# ---------------------------------------------------------------------------

class PortfolioSummary(BaseModel):
    total_equity: Decimal
    unrealized_pnl: Decimal
    realized_pnl_today: Decimal
    positions_count: int
    equity_curve: list[tuple[int, float]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Backtest
# ---------------------------------------------------------------------------

class BacktestRequest(BaseModel):
    strategy: str
    instrument_id: str
    interval: str = "1m"
    start: str           # YYYY-MM-DD
    end: str             # YYYY-MM-DD
    balance: float = 10_000
    leverage: int = 10


class BacktestResponse(BaseModel):
    strategy: str
    instrument_id: str
    interval: str
    start: str
    end: str
    total_return_pct: float
    max_drawdown_pct: float
    sharpe_ratio: Optional[float] = None
    sortino_ratio: Optional[float] = None
    calmar_ratio: Optional[float] = None
    win_rate_pct: float
    num_trades: int
    signal_rejection_rate_pct: float
    equity_curve: list[tuple[int, float]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Webhook (TradingView)
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Trade Record (decision chain)
# ---------------------------------------------------------------------------

class TradeRecord(BaseModel):
    trade_id: str                              # "{strategy}:{instrument}:{open_ts}"
    strategy_id: str
    instrument_id: str
    side: str                                  # LONG / SHORT
    open_time: str                             # ISO 8601 UTC
    close_time: Optional[str] = None           # None if still open
    entry_price: Decimal
    exit_price: Optional[Decimal] = None
    quantity: Decimal
    realized_pnl: Optional[Decimal] = None
    commission: Optional[Decimal] = None
    net_pnl: Optional[Decimal] = None
    is_open: bool = False
    signal_source: str = "strategy"            # "tradingview_webhook" / strategy name
    risk_checked: bool = True
    risk_decision: str = "APPROVED"            # APPROVED / REDUCED / DENIED
    ai_action: Optional[str] = None            # e.g. "PAUSE_STRATEGY" if AI intervened


# ---------------------------------------------------------------------------
# Webhook (TradingView)
# ---------------------------------------------------------------------------

class WebhookSignal(BaseModel):
    strategy: str
    exchange: str
    instrument_id: str
    action: str          # LONG / SHORT / EXIT
    price: Optional[Decimal] = None
    stop_loss: Optional[Decimal] = None
    comment: Optional[str] = None


class WebhookResponse(BaseModel):
    received: bool
    routed_to: Optional[str] = None
    message: str
