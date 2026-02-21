"""Backtest execution route."""

from __future__ import annotations

from decimal import Decimal
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException

from ztrade.webapi.schemas import BacktestRequest, BacktestResponse

router = APIRouter(prefix="/backtest", tags=["backtest"])


def _parse_date_ms(s: str) -> int:
    dt = datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def _load_strategy(name: str, instrument_id: str, clock):
    if name == "ma_cross":
        from ztrade.signal.strategies.ma_cross import MACrossStrategy
        return MACrossStrategy(clock=clock, instrument_id=instrument_id)
    return None


@router.post("", response_model=BacktestResponse)
def run_backtest(req: BacktestRequest):
    """Run a historical backtest and return performance metrics."""
    from ztrade.backtest.engine import BacktestConfig, BacktestEngine
    from ztrade.infra.clock import SimulatedClock

    clock = SimulatedClock()
    strategy = _load_strategy(req.strategy, req.instrument_id, clock)
    if strategy is None:
        raise HTTPException(status_code=400, detail=f"Unknown strategy '{req.strategy}'")

    try:
        config = BacktestConfig(
            instrument_id=req.instrument_id,
            interval=req.interval,
            start_ms=_parse_date_ms(req.start),
            end_ms=_parse_date_ms(req.end),
            initial_balance=Decimal(str(req.balance)),
            leverage=req.leverage,
        )
        engine = BacktestEngine(config=config, strategy=strategy)
        result = engine.run()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    equity_curve = [(ts, float(v)) for ts, v in result.equity_curve]

    return BacktestResponse(
        strategy=req.strategy,
        instrument_id=req.instrument_id,
        interval=req.interval,
        start=req.start,
        end=req.end,
        total_return_pct=float(result.total_return_pct),
        max_drawdown_pct=float(result.max_drawdown_pct),
        sharpe_ratio=result.sharpe_ratio,
        sortino_ratio=result.sortino_ratio,
        calmar_ratio=result.calmar_ratio,
        win_rate_pct=float(result.win_rate_pct),
        num_trades=result.num_trades,
        signal_rejection_rate_pct=float(result.signal_rejection_rate_pct),
        equity_curve=equity_curve,
    )
