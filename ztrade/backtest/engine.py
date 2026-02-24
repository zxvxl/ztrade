"""BacktestEngine — SimulatedClock-driven historical simulation.

Reference: ADR-007 (Backtest-Live shared engine)
           SYSTEM_ARCHITECTURE_v7.md §13 (Backtest)

Architecture:
  BacktestEngine wires all shared components together using backtest
  implementations (SimulatedClock, BacktestMessageBus, BacktestExecutor)
  and drives them through historical candle data.

Execution order per bar:
  1. Advance SimulatedClock to candle ts_open.
  2. Process pending order fills from the PREVIOUS bar (simulated matching).
  3. Feed closed candle through DataEngine → SignalEngine → RiskEngine → Portfolio.
  4. Record equity snapshot.

Usage:
    from ztrade.backtest.engine import BacktestEngine, BacktestConfig

    config = BacktestConfig(
        instrument_id="BTCUSDT",
        interval="1m",
        start_ms=...,
        end_ms=...,
        initial_balance=Decimal("10000"),
    )
    engine = BacktestEngine(config, strategy=MACrossStrategy(...))
    result = engine.run()
    print(f"Sharpe: {result.sharpe_ratio:.2f}")
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from ztrade.core.events.risk import RiskDecision, RiskDecisionEvent
from ztrade.core.interfaces import IClock
from ztrade.data.data_engine import DataEngine
from ztrade.data.historical_source import HistoricalDataSource
from ztrade.execution.execution_engine import ExecutionEngine
from ztrade.execution.order_processor import OrderProcessor
from ztrade.infra.cache import Cache
from ztrade.infra.clock import SimulatedClock
from ztrade.infra.message_bus import BacktestMessageBus
from ztrade.portfolio.portfolio import Portfolio
from ztrade.risk.protection_engine import ProtectionEngine
from ztrade.risk.risk_engine import RiskEngine
from ztrade.signal.base_strategy import BaseStrategy
from ztrade.signal.signal_engine import SignalEngine

from .fee_model import BaseFeeModel, MakerTakerFeeModel
from .fill_model import BaseFillModel, SlippageFillModel
from .metrics import BacktestResult, MetricsCalculator, TradeRecord
from .simulated_matching import BacktestExecutor

logger = logging.getLogger(__name__)


@dataclass
class BacktestConfig:
    """Configuration for a single backtest run."""

    instrument_id: str
    interval: str
    start_ms: int
    end_ms: int
    initial_balance: Decimal = Decimal("10000")
    leverage: int = 10
    exchange: str = "backtest"
    data_root: Optional[str] = None
    fill_model: Optional[BaseFillModel] = None
    fee_model: Optional[BaseFeeModel] = None
    # Additional instruments to feed data for (e.g. correlated pairs)
    extra_instruments: list[str] = field(default_factory=list)


class BacktestEngine:
    """Runs a complete historical simulation.

    All shared engines (DataEngine, SignalEngine, RiskEngine, Portfolio,
    ExecutionEngine) are wired with backtest-mode implementations.

    Args:
        config:   BacktestConfig.
        strategy: A single BaseStrategy instance.
                  For multi-strategy, register them manually via signal_engine.
    """

    def __init__(
        self,
        config: BacktestConfig,
        strategy: BaseStrategy,
    ) -> None:
        self._config = config
        self._strategy = strategy

        # -- Infrastructure (backtest implementations) ----------------------
        self._clock = SimulatedClock()
        self._bus = BacktestMessageBus()
        self._cache = Cache(config.exchange)

        # Set initial balance
        self._cache.update_account({
            "balance": str(config.initial_balance),
            "used_margin": "0",
        })

        # -- Backtest executor (drives fills from SimulatedMatching) --------
        self._executor = BacktestExecutor(
            clock=self._clock,
            cache=self._cache,
            fill_model=config.fill_model or SlippageFillModel(),
            fee_model=config.fee_model or MakerTakerFeeModel(),
        )

        # -- Shared engines (identical to Live mode) ------------------------
        self._processor = OrderProcessor(cache=self._cache, bus=self._bus)
        self._executor.set_processor(self._processor)
        self._exec_engine = ExecutionEngine(
            clock=self._clock,
            bus=self._bus,
            cache=self._cache,
            executor=self._executor,
            processor=self._processor,
            default_leverage=config.leverage,
        )
        self._portfolio = Portfolio(
            clock=self._clock,
            bus=self._bus,
            cache=self._cache,
        )
        self._risk_engine = RiskEngine(
            clock=self._clock,
            bus=self._bus,
            cache=self._cache,
            default_leverage=config.leverage,
        )
        self._data_engine = DataEngine(
            clock=self._clock,
            bus=self._bus,
            cache=self._cache,
        )
        self._signal_engine = SignalEngine(
            clock=self._clock,
            bus=self._bus,
            cache=self._cache,
        )
        self._signal_engine.register_strategy(strategy)

        # -- ProtectionEngine (dual-layer stop loss) -------------------------
        self._protection_engine = ProtectionEngine(
            clock=self._clock,
            bus=self._bus,
            cache=self._cache,
            execution_engine=self._exec_engine,
        )

        # -- Historical data source -----------------------------------------
        self._source = HistoricalDataSource(data_root=config.data_root)

        # -- Metrics tracking -----------------------------------------------
        self._result = BacktestResult()
        self._result.initial_equity = config.initial_balance

        # Subscribe to risk decisions for signal stats
        self._bus.subscribe("events.risk_decision.*", self._on_risk_decision)

        # Subscribe to position events for protection registration
        self._bus.subscribe("events.position.*", self._on_position_event)

        # Track stop loss from signals for protection registration
        self._signal_stop_loss: dict[str, Decimal] = {}  # key: "strategy_id:instrument_id"

    # ---- Public API -------------------------------------------------------

    def run(self) -> BacktestResult:
        """Execute the backtest and return computed metrics."""
        cfg = self._config
        logger.info(
            "Backtest starting: %s/%s [%s → %s] balance=%s",
            cfg.instrument_id, cfg.interval,
            _ms_to_str(cfg.start_ms), _ms_to_str(cfg.end_ms),
            cfg.initial_balance,
        )

        candles = self._source.get_candles(
            cfg.instrument_id, cfg.interval, cfg.start_ms, cfg.end_ms
        )

        if not candles:
            logger.warning("No candles loaded for %s/%s", cfg.instrument_id, cfg.interval)
            return self._result

        logger.info("Loaded %d candles", len(candles))

        for candle in candles:
            # 1. Advance clock
            bar_dt = datetime.fromtimestamp(candle.ts_open / 1000, tz=timezone.utc)
            self._clock.advance_to(bar_dt)

            # 2. Process fills for PREVIOUS bar's pending orders
            self._executor.on_candle(candle)

            # 3. Feed candle through data pipeline
            #    DataEngine → publishes CandleEvent → SignalEngine → RiskEngine
            self._data_engine.on_raw_candle(candle)

            # 4. Record equity snapshot
            self._snapshot_equity()

        # Final equity snapshot
        self._snapshot_equity()

        # Build trade records from portfolio history
        self._build_trade_records()

        # Compute metrics
        calculator = MetricsCalculator()
        calculator.compute(self._result)

        logger.info(
            "Backtest complete: %d trades, return=%.2f%%, sharpe=%.2f, max_dd=%.2f%%",
            self._result.num_trades,
            float(self._result.total_return_pct),
            self._result.sharpe_ratio or 0.0,
            float(self._result.max_drawdown_pct),
        )
        return self._result

    # ---- Internal helpers -------------------------------------------------

    def _snapshot_equity(self) -> None:
        """Record current equity to the equity curve."""
        account = self._cache.get_account()
        balance = Decimal(str(account.get("balance", self._config.initial_balance)))
        unrealized = self._portfolio.get_total_unrealized_pnl()
        equity = balance + unrealized
        ts = self._clock.timestamp_ms()
        self._result.equity_curve.append((ts, equity))

    def _on_risk_decision(self, event: RiskDecisionEvent) -> None:
        self._result.total_signals += 1
        if event.decision == RiskDecision.APPROVED:
            self._result.approved_signals += 1
        else:
            self._result.rejected_signals += 1

        # Track stop loss from signal for protection registration
        signal = event.signal_event
        key = f"{signal.strategy_id}:{signal.instrument_id}"
        self._signal_stop_loss[key] = signal.stop_loss

    def _on_position_event(self, event) -> None:
        from ztrade.core.events.position import PositionOpened

        if isinstance(event, PositionOpened):
            key = f"{event.strategy_id}:{event.instrument_id}"
            stop_loss = self._signal_stop_loss.pop(key, None)

            if stop_loss and stop_loss > 0:
                direction = event.side  # "LONG" or "SHORT"
                self._protection_engine.register_protection(
                    position_id=event.position_id,
                    instrument_id=event.instrument_id,
                    strategy_id=event.strategy_id,
                    direction=direction,
                    quantity=event.quantity,
                    stop_price=stop_loss,
                )
                logger.debug(
                    "Protection registered for %s: %s @%s",
                    event.position_id, direction, stop_loss
                )

    def _build_trade_records(self) -> None:
        """Convert closed positions into TradeRecord list.

        Each closed Position has an opening fill and a closing fill.
        We extract entry/exit price directly from the position's fills.
        """
        for pos in self._portfolio.get_closed_positions():
            if not pos.fills:
                continue
            entry_fill = pos.fills[0]
            exit_fill = pos.fills[-1]
            side = "LONG" if pos.side.value == "LONG" else "SHORT"
            commission = sum(
                getattr(f, "commission", Decimal(0)) for f in pos.fills
            )
            record = TradeRecord(
                instrument_id=pos.instrument_id,
                strategy_id=pos.strategy_id,
                side=side,
                entry_price=entry_fill.last_px,
                exit_price=exit_fill.last_px,
                quantity=entry_fill.last_qty,
                commission=commission,
                entry_ts=entry_fill.ts_event,
                exit_ts=exit_fill.ts_event,
            )
            self._result.trades.append(record)


def _ms_to_str(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
