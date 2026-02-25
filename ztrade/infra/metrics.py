"""Prometheus metrics for Z-Trade.

All metric updates are wrapped in try/except so that instrumentation
never crashes the trading system.
"""

from __future__ import annotations

import logging

from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
    CONTENT_TYPE_LATEST,
)

logger = logging.getLogger(__name__)

REGISTRY = CollectorRegistry()

# ---- Counters ----------------------------------------------------------------

ORDERS_TOTAL = Counter(
    "ztrade_orders_total",
    "Total orders by side and status",
    labelnames=["side", "status"],
    registry=REGISTRY,
)

RISK_DECISIONS_TOTAL = Counter(
    "ztrade_risk_decisions_total",
    "Total risk decisions by outcome",
    labelnames=["outcome"],
    registry=REGISTRY,
)

# ---- Histograms --------------------------------------------------------------

ORDER_SUBMIT_LATENCY_MS = Histogram(
    "ztrade_order_submit_latency_ms",
    "Order submission latency in milliseconds",
    labelnames=["instrument_id"],
    buckets=(10, 50, 100, 500, 1000, 5000),
    registry=REGISTRY,
)

CANDLE_LAG_MS = Histogram(
    "ztrade_candle_lag_ms",
    "Candle data lag in milliseconds",
    labelnames=["instrument_id", "interval"],
    buckets=(100, 500, 1000, 5000, 10000),
    registry=REGISTRY,
)

# ---- Gauges ------------------------------------------------------------------

OPEN_POSITIONS_COUNT = Gauge(
    "ztrade_open_positions_count",
    "Number of currently open positions",
    registry=REGISTRY,
)

UNREALIZED_PNL_USDT = Gauge(
    "ztrade_unrealized_pnl_usdt",
    "Unrealized PnL in USDT",
    registry=REGISTRY,
)


# ---- Helper functions --------------------------------------------------------

def record_order(side: str, status: str) -> None:
    try:
        ORDERS_TOTAL.labels(side=side, status=status).inc()
    except Exception:
        logger.debug("Failed to record order metric", exc_info=True)


def record_risk_decision(outcome: str) -> None:
    try:
        RISK_DECISIONS_TOTAL.labels(outcome=outcome).inc()
    except Exception:
        logger.debug("Failed to record risk decision metric", exc_info=True)


def record_order_latency(instrument_id: str, latency_ms: float) -> None:
    try:
        ORDER_SUBMIT_LATENCY_MS.labels(instrument_id=instrument_id).observe(latency_ms)
    except Exception:
        logger.debug("Failed to record order latency metric", exc_info=True)


def record_candle_lag(instrument_id: str, interval: str, lag_ms: float) -> None:
    try:
        CANDLE_LAG_MS.labels(instrument_id=instrument_id, interval=interval).observe(lag_ms)
    except Exception:
        logger.debug("Failed to record candle lag metric", exc_info=True)


def set_positions_count(n: int) -> None:
    try:
        OPEN_POSITIONS_COUNT.set(n)
    except Exception:
        logger.debug("Failed to set positions count metric", exc_info=True)


def set_unrealized_pnl(value: float) -> None:
    try:
        UNREALIZED_PNL_USDT.set(value)
    except Exception:
        logger.debug("Failed to set unrealized PnL metric", exc_info=True)
