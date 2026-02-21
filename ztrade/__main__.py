"""Z-Trade CLI entry point.

Usage:
    python -m ztrade backtest \\
        --strategy ma_cross \\
        --instrument BTCUSDT \\
        --interval 1m \\
        --start 2024-01-01 \\
        --end 2024-06-01 \\
        --balance 10000

Available commands:
    backtest    Run a historical backtest
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path


def _parse_date(s: str) -> int:
    """Parse YYYY-MM-DD to epoch milliseconds."""
    dt = datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def cmd_backtest(args: argparse.Namespace) -> int:
    from ztrade.backtest.engine import BacktestConfig, BacktestEngine
    from ztrade.infra.clock import SimulatedClock

    # Load strategy
    strategy = _load_strategy(args.strategy, args.instrument)
    if strategy is None:
        print(f"ERROR: Unknown strategy '{args.strategy}'", file=sys.stderr)
        return 1

    config = BacktestConfig(
        instrument_id=args.instrument,
        interval=args.interval,
        start_ms=_parse_date(args.start),
        end_ms=_parse_date(args.end),
        initial_balance=Decimal(str(args.balance)),
        leverage=args.leverage,
        data_root=args.data_root,
    )

    engine = BacktestEngine(config=config, strategy=strategy)
    result = engine.run()

    # Print summary
    print("\n" + "=" * 50)
    print(f"  Z-Trade Backtest Results")
    print("=" * 50)
    print(f"  Strategy:        {args.strategy}")
    print(f"  Instrument:      {args.instrument} ({args.interval})")
    print(f"  Period:          {args.start} → {args.end}")
    print(f"  Initial balance: ${float(result.initial_equity):,.2f}")
    print(f"  Final equity:    ${float(result.final_equity):,.2f}")
    print(f"  Total return:    {float(result.total_return_pct):.2f}%")
    print(f"  Max drawdown:    {float(result.max_drawdown_pct):.2f}%")
    print(f"  Sharpe ratio:    {result.sharpe_ratio:.3f}" if result.sharpe_ratio else "  Sharpe ratio:    N/A")
    print(f"  Sortino ratio:   {result.sortino_ratio:.3f}" if result.sortino_ratio else "  Sortino ratio:   N/A")
    print(f"  Calmar ratio:    {result.calmar_ratio:.3f}" if result.calmar_ratio else "  Calmar ratio:    N/A")
    print(f"  Win rate:        {float(result.win_rate_pct):.1f}%")
    print(f"  Trades:          {result.num_trades}")
    print(f"  Signals:         {result.total_signals} total / {result.rejected_signals} rejected "
          f"({float(result.signal_rejection_rate_pct):.1f}%)")
    print("=" * 50)

    # Save JSON report
    if args.output:
        report = {
            "strategy": args.strategy,
            "instrument": args.instrument,
            "interval": args.interval,
            "period": {"start": args.start, "end": args.end},
            "initial_balance": float(result.initial_equity),
            "final_equity": float(result.final_equity),
            "total_return_pct": float(result.total_return_pct),
            "max_drawdown_pct": float(result.max_drawdown_pct),
            "sharpe_ratio": result.sharpe_ratio,
            "sortino_ratio": result.sortino_ratio,
            "calmar_ratio": result.calmar_ratio,
            "win_rate_pct": float(result.win_rate_pct),
            "num_trades": result.num_trades,
            "signal_rejection_rate_pct": float(result.signal_rejection_rate_pct),
        }
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2))
        print(f"\n  Report saved: {out_path}")

    return 0


def _load_strategy(name: str, instrument_id: str):
    """Load a built-in strategy by name."""
    from ztrade.infra.clock import SimulatedClock

    clock = SimulatedClock()

    if name == "ma_cross":
        from ztrade.signal.strategies.ma_cross import MACrossStrategy
        return MACrossStrategy(clock=clock, instrument_id=instrument_id)

    return None


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    parser = argparse.ArgumentParser(
        prog="ztrade",
        description="Z-Trade automated trading system",
    )
    sub = parser.add_subparsers(dest="command")

    bt = sub.add_parser("backtest", help="Run historical backtest")
    bt.add_argument("--strategy", required=True, help="Strategy name (e.g. ma_cross)")
    bt.add_argument("--instrument", required=True, help="Instrument ID (e.g. BTCUSDT)")
    bt.add_argument("--interval", default="1m", help="Candle interval (default: 1m)")
    bt.add_argument("--start", required=True, help="Start date YYYY-MM-DD")
    bt.add_argument("--end", required=True, help="End date YYYY-MM-DD")
    bt.add_argument("--balance", type=float, default=10000, help="Initial balance USD")
    bt.add_argument("--leverage", type=int, default=10, help="Leverage (default: 10)")
    bt.add_argument("--data-root", default=None, help="Path to candles data directory")
    bt.add_argument("--output", default=None, help="Save JSON report to file")

    args = parser.parse_args()

    if args.command == "backtest":
        return cmd_backtest(args)

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
