"""SignalEngine — strategy lifecycle management and signal dispatch.

Reference: SYSTEM_ARCHITECTURE_v7.md §7.4 (SignalEngine)
           ADR-018 §4 (SignalEvent routing)

Responsibilities:
1. Manage registered strategy instances.
2. Route incoming CandleEvents to matching strategies.
3. Apply R0 pre-filter (FilterChain) to each emitted Signal before publishing.
4. Publish approved SignalEvents on the MessageBus.
5. Route RiskDecisionEvents back to the originating strategy.
6. Write signal_traces to DecisionStore for decision traceability.

R0 FilterChain rules (pre-risk checks):
- R0-a: Signal MUST include stop_loss (non-EXIT).
- R0-b: LONG: stop_loss MUST be < candle.close; SHORT: stop_loss MUST be > candle.close.
- R0-b2: Stop distance must be within [0.1%, 10%].
- R0-c: HALTED state fast rejection.
- R0-d: Symbol exposure >= 30% fast rejection (optional).
- EXIT: stop_loss not required, bypasses all checks.

Topic subscribed: events.candle.{instrument_id}.{interval}
Topic published:  events.signal.{strategy_id}
"""

from __future__ import annotations

import logging
import time
import uuid
from decimal import Decimal
from typing import TYPE_CHECKING, Optional

from ztrade.core.decision_trace import CandleSnapshot, MarketSnapshot, SignalTrace
from ztrade.core.entities.signal import Signal, SignalType
from ztrade.core.events.market import CandleEvent, SignalEvent
from ztrade.core.events.risk import RiskDecisionEvent
from ztrade.core.interfaces import IClock, IMessageBus
from ztrade.infra.cache import Cache

from .base_strategy import BaseStrategy

if TYPE_CHECKING:
    from ztrade.infra.decision_store import DecisionStore

logger = logging.getLogger(__name__)


class FilterChain:
    """R0 pre-filter applied to every signal before risk engine evaluation.

    Filters are stateless validators.  A signal is rejected if ANY filter
    returns a non-None rejection reason string.
    """

    def __init__(
        self,
        risk_engine=None,
        portfolio=None,
        min_stop_distance: Decimal = Decimal("0.001"),   # 0.1%
        max_stop_distance: Decimal = Decimal("0.10"),     # 10%
    ) -> None:
        self._risk_engine = risk_engine
        self._portfolio = portfolio
        self._min_stop_distance = min_stop_distance
        self._max_stop_distance = max_stop_distance

    def validate(self, signal: Signal, candle: CandleEvent) -> Optional[str]:
        """Validate signal against the candle that triggered it.

        Returns:
            None if the signal passes all filters.
            str  with rejection reason if the signal is invalid.
        """
        # EXIT signals bypass all checks
        if signal.signal_type == SignalType.EXIT:
            return None

        # R0-a: stop_loss must exist for non-EXIT signals
        if signal.stop_loss is None:
            return "R0: stop_loss is required for non-EXIT signals"

        # R0-b: direction check
        if signal.signal_type == SignalType.LONG:
            if signal.stop_loss >= candle.close:
                return (
                    f"R0: LONG stop_loss ({signal.stop_loss}) must be "
                    f"< close ({candle.close})"
                )
        elif signal.signal_type == SignalType.SHORT:
            if signal.stop_loss <= candle.close:
                return (
                    f"R0: SHORT stop_loss ({signal.stop_loss}) must be "
                    f"> close ({candle.close})"
                )

        # R0-b2: stop distance reasonableness [0.1%, 10%]
        if candle.close > 0:
            stop_distance = abs(candle.close - signal.stop_loss) / candle.close
            if stop_distance < self._min_stop_distance:
                return (
                    f"R0: stop distance {stop_distance:.4%} below minimum "
                    f"{self._min_stop_distance:.2%}"
                )
            if stop_distance > self._max_stop_distance:
                return (
                    f"R0: stop distance {stop_distance:.4%} exceeds maximum "
                    f"{self._max_stop_distance:.2%}"
                )

        # R0-c: HALTED state fast rejection
        if self._risk_engine is not None and self._risk_engine.is_halted:
            return "R0: RiskEngine is HALTED, all opens blocked"

        # R0-d: symbol exposure fast check (optional, R3 in RiskEngine is the full check)
        if self._portfolio is not None:
            try:
                symbol_exposure = self._portfolio.get_symbol_exposure_pct(
                    signal.instrument_id
                )
                if symbol_exposure >= Decimal("0.30"):
                    return (
                        f"R0: symbol {signal.instrument_id} exposure "
                        f"{symbol_exposure:.2%} >= 30% limit"
                    )
            except Exception:
                pass  # data unavailable — skip, R3 will catch in RiskEngine

        return None


class SignalEngine:
    """Orchestrates strategy execution and signal dispatch.

    Usage:
        engine = SignalEngine(clock=clock, bus=bus, cache=cache)
        engine.register_strategy(my_strategy)
        # Then SignalEngine subscribes automatically via MessageBus

    Subscription happens on register_strategy().
    Strategies are invoked synchronously within on_candle().
    """

    def __init__(
        self,
        clock: IClock,
        bus: IMessageBus,
        cache: Cache,
        *,
        node_id: str = "unknown",
        decision_store: Optional[DecisionStore] = None,
        risk_engine=None,
        portfolio=None,
    ) -> None:
        self._clock = clock
        self._bus = bus
        self._cache = cache
        self._node_id = node_id
        self._decision_store = decision_store
        self._filter_chain = FilterChain(risk_engine=risk_engine, portfolio=portfolio)
        self._paused = False
        self._in_risk_callback = False
        # strategy_id -> strategy instance
        self._strategies: dict[str, BaseStrategy] = {}
        # instrument_id -> list of strategy_ids
        self._instrument_strategies: dict[str, list[str]] = {}

        # Subscribe to risk decisions to route back to strategies
        self._bus.subscribe("events.risk_decision.*", self._on_risk_decision)

    def register_strategy(self, strategy: BaseStrategy) -> None:
        """Register a strategy and subscribe it to its required instruments.

        Args:
            strategy: A concrete BaseStrategy instance.

        Raises:
            ValueError: If a strategy with the same ID is already registered.
        """
        sid = strategy.strategy_id
        if sid in self._strategies:
            raise ValueError(f"Strategy '{sid}' is already registered")

        self._strategies[sid] = strategy

        for instrument_id in strategy.instruments:
            if instrument_id not in self._instrument_strategies:
                self._instrument_strategies[instrument_id] = []
                # Subscribe to all intervals for this instrument via wildcard
                topic = f"events.candle.{instrument_id}.*"
                self._bus.subscribe(topic, self._on_candle)
                logger.info("Subscribed to '%s'", topic)

            if sid not in self._instrument_strategies[instrument_id]:
                self._instrument_strategies[instrument_id].append(sid)

        logger.info("Registered strategy '%s' for instruments %s", sid, strategy.instruments)

    def unregister_strategy(self, strategy_id: str) -> None:
        """Remove a strategy from the engine."""
        if strategy_id not in self._strategies:
            return

        strategy = self._strategies.pop(strategy_id)
        for instrument_id in strategy.instruments:
            ids = self._instrument_strategies.get(instrument_id, [])
            if strategy_id in ids:
                ids.remove(strategy_id)

        logger.info("Unregistered strategy '%s'", strategy_id)

    def pause(self) -> None:
        """Suspend signal generation (order tracking continues)."""
        self._paused = True
        logger.info("SignalEngine paused")

    def resume(self) -> None:
        """Resume signal generation."""
        self._paused = False
        logger.info("SignalEngine resumed")

    @property
    def is_paused(self) -> bool:
        return self._paused

    def _on_candle(self, event: CandleEvent) -> None:
        """Called by MessageBus for every candle event."""
        if not event.is_closed:
            return
        if self._paused:
            return

        strategy_ids = self._instrument_strategies.get(event.instrument_id, [])
        for sid in list(strategy_ids):
            strategy = self._strategies.get(sid)
            if strategy is None:
                continue
            try:
                signal = strategy.on_candle(event)
            except Exception:
                logger.error(
                    "Strategy '%s' raised in on_candle: %s",
                    sid, event.instrument_id, exc_info=True
                )
                continue

            if signal is None:
                continue

            self._process_signal(signal, event)

    def _process_signal(self, signal: Signal, candle: CandleEvent) -> None:
        """Apply R0 filter and publish if signal is valid."""
        if self._in_risk_callback:
            logger.error(
                "Signal from '%s' rejected: generated inside on_risk_decision callback",
                signal.strategy_id,
            )
            return

        rejection = self._filter_chain.validate(signal, candle)
        if rejection:
            logger.warning(
                "Signal from '%s' rejected by FilterChain: %s",
                signal.strategy_id,
                rejection,
            )
            self._write_signal_trace(signal, candle, r0_result=rejection)
            return

        signal_event = SignalEvent(
            signal_id=signal.signal_id or str(uuid.uuid4()),
            strategy_id=signal.strategy_id,
            instrument_id=signal.instrument_id,
            signal_type=signal.signal_type,
            stop_loss=signal.stop_loss,
            take_profit=signal.take_profit,
            quantity_hint=signal.quantity,
            ts_event=self._clock.timestamp_ms(),
        )

        topic = f"events.signal.{signal.strategy_id}"
        self._bus.publish(topic, signal_event)
        logger.debug(
            "Published %s signal for %s from strategy '%s'",
            signal.signal_type.value,
            signal.instrument_id,
            signal.strategy_id,
        )
        self._write_signal_trace(signal, candle, r0_result="PASS")

    def _on_risk_decision(self, event: RiskDecisionEvent) -> None:
        """Route RiskDecisionEvent back to the originating strategy."""
        sid = event.signal_event.strategy_id
        strategy = self._strategies.get(sid)
        if strategy is None:
            return
        self._in_risk_callback = True
        try:
            strategy.on_risk_decision(event)
        except Exception:
            logger.error(
                "Strategy '%s' raised in on_risk_decision", sid, exc_info=True
            )
        finally:
            self._in_risk_callback = False

    # -----------------------------------------------------------------
    # Gap 3: WebAPI helpers
    # -----------------------------------------------------------------

    def get_strategies(self) -> list[dict]:
        """Return list of registered strategies with basic info.

        Used by WebAPI GET /api/v1/strategies.
        """
        result = []
        for sid, strategy in self._strategies.items():
            result.append({
                "name": sid,
                "instruments": list(strategy.instruments),
                "enabled": not getattr(strategy, "paused", False),
            })
        return result

    def get_strategy_detail(self, strategy_id: str) -> Optional[dict]:
        """Return detailed info for a single strategy, or None if not found."""
        strategy = self._strategies.get(strategy_id)
        if strategy is None:
            return None
        return {
            "name": strategy_id,
            "instruments": list(strategy.instruments),
            "enabled": not getattr(strategy, "paused", False),
        }

    # -----------------------------------------------------------------
    # Gap 4: Signal trace persistence
    # -----------------------------------------------------------------

    def _write_signal_trace(
        self,
        signal: Signal,
        candle: CandleEvent,
        r0_result: str,
    ) -> None:
        """Write signal trace to DecisionStore for decision traceability."""
        if self._decision_store is None:
            return
        try:
            candle_snap = CandleSnapshot(
                interval=candle.interval,
                open_time_ms=candle.ts_open,
                open=candle.open,
                high=candle.high,
                low=candle.low,
                close=candle.close,
                volume=candle.volume,
            )
            market_snap = MarketSnapshot(
                timestamp_ms=self._clock.timestamp_ms(),
                symbol=signal.instrument_id,
                current_price=candle.close,
                bid_price=candle.close,
                ask_price=candle.close,
                candles={candle.interval: candle_snap},
            )
            trace = SignalTrace(
                trace_id=signal.signal_id or SignalTrace.generate_id(),
                timestamp_ms=self._clock.timestamp_ms(),
                source="SignalEngine",
                strategy_name=signal.strategy_id,
                symbol=signal.instrument_id,
                direction=signal.signal_type.value,
                market_snapshot=market_snap,
                reason_text=r0_result,
            )
            self._decision_store.save_signal_trace(trace)
        except Exception as e:
            logger.warning("Failed to write signal trace: %s", e)
