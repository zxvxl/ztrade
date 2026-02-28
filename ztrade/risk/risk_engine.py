"""RiskEngine — 9-rule chain evaluation with HALTED state machine.

Reference: SYSTEM_ARCHITECTURE_v7.md §12.5 (RiskEngine)

Rule execution order:
  Phase 1 — Reject first (fail-fast):
    R1: Daily loss circuit breaker  → REJECT + HALTED
    R4: Symbol daily loss           → REJECT
    R7: Maximum leverage            → REJECT

  Phase 2 — Quantity reduction (sequential):
    R2: Single trade risk limit     → REDUCE
    R3: Symbol position limit       → REDUCE
    R5: Total margin limit          → REDUCE
    R6: Same-direction exposure     → REDUCE

  Phase 3 — Post-reduction validation:
    Minimum effective value ($100)  → REJECT if qty too small

  Phase 4 — Informational:
    R8: Liquidation distance        → ALERT only

EXIT signals bypass all rules and are always APPROVED.

HALTED state:
  - Entered when R1 triggers
  - Blocks all new OPEN signals
  - CLOSE/EXIT signals always pass
  - Reset by calling reset_daily_state() (typically at 00:00 UTC)
"""

from __future__ import annotations

import logging
import time
import uuid
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Optional

from ztrade.core.events.market import SignalEvent, SignalType
from ztrade.core.events.risk import RiskDecision, RiskDecisionEvent, RiskSnapshot
from ztrade.core.events.system import AlertEvent, AlertLevel
from ztrade.core.interfaces import IClock, IMessageBus
from ztrade.infra.cache import Cache

from .position_sizer import PositionSizer
from .rules import (
    R1DailyLoss, R2SingleRisk, R3SymbolPosition, R4SymbolDailyLoss,
    R5Margin, R6SameDirection, R7Leverage, R8Liquidation,
    R9StrategyExposure,
    RiskContext, RuleOutcome,
)
from .risk_tracing import RiskTracer, quick_record_risk_decision

logger = logging.getLogger(__name__)

# Minimum notional value for an approved order (USD)
MIN_EFFECTIVE_VALUE_USDT = Decimal("100")

# Default instrument leverage (used when not configured per-instrument)
DEFAULT_LEVERAGE = 10


class EngineState(str, Enum):
    READY = "READY"
    HALTED = "HALTED"


class RiskEngine:
    """Evaluates signals through the 9-rule chain and publishes RiskDecisionEvents.

    Subscribes to: events.signal.{strategy_id}  (wildcard: events.signal.*)
    Publishes to:  events.risk_decision.{strategy_id}

    Usage:
        engine = RiskEngine(clock=clock, bus=bus, cache=cache)
        engine.set_account_balance(Decimal("10000"))
        # Then signals flow through automatically via MessageBus
    """

    def __init__(
        self,
        clock: IClock,
        bus: IMessageBus,
        cache: Cache,
        sizer: Optional[PositionSizer] = None,
        min_effective_value: Decimal = MIN_EFFECTIVE_VALUE_USDT,
        default_leverage: int = DEFAULT_LEVERAGE,
        runtime_config=None,
        decision_store=None,
        *,
        node_id: str = "unknown",
    ) -> None:
        self._clock = clock
        self._bus = bus
        self._cache = cache
        self._node_id = node_id
        self._sizer = sizer or PositionSizer()
        self._min_effective_value = min_effective_value
        self._default_leverage = default_leverage
        self._state = EngineState.READY
        self._halted_since_ms: Optional[int] = None
        self._runtime_config = runtime_config  # Optional[RuntimeConfig]
        self._decision_store = decision_store

        # Initialize risk tracer for decision logging
        self._tracer = RiskTracer(decision_store)

        # Build rule instances (defaults or from runtime_config)
        self._r1 = R1DailyLoss()
        self._r2 = R2SingleRisk()
        self._r3 = R3SymbolPosition()
        self._r4 = R4SymbolDailyLoss()
        self._r5 = R5Margin()
        self._r6 = R6SameDirection()
        self._r7 = R7Leverage()
        self._r8 = R8Liquidation()
        self._r9 = R9StrategyExposure()
        if runtime_config is not None:
            self.update_params()

        # Subscribe to all signal topics
        self._bus.subscribe("events.signal.*", self._on_signal_event)
        # Subscribe to 1m candles for position monitoring (R1/R5 monitoring)
        self._bus.subscribe("events.candle.*.1m", self._on_candle_for_monitoring)
        logger.info("RiskEngine initialized (state=READY)")

    # ---- Public API -------------------------------------------------------

    @property
    def state(self) -> EngineState:
        return self._state

    @property
    def is_halted(self) -> bool:
        return self._state == EngineState.HALTED

    def reset_daily_state(self) -> None:
        """Reset HALTED state and daily PnL counters (call at 00:00 UTC)."""
        was_halted = self._state == EngineState.HALTED
        self._state = EngineState.READY
        self._halted_since_ms = None
        self._cache.reset_daily_pnl()
        if was_halted:
            self._publish_alert(
                AlertLevel.INFO,
                "RiskEngine daily reset: HALTED state cleared",
            )
        logger.info("RiskEngine daily state reset (state=READY)")

    def update_params(self) -> None:
        """Rebuild rule instances using current RuntimeConfig values.

        Call this after updating RuntimeConfig to apply new thresholds
        without restarting the process.
        """
        rt = self._runtime_config
        if rt is None:
            return

        def _pct(key: str, default: float) -> Decimal:
            return Decimal(str(rt.get(key, default) / 100.0))

        self._r1 = R1DailyLoss(limit=_pct("max_daily_loss_pct", 5.0))
        self._r2 = R2SingleRisk(limit=_pct("single_risk_pct", 2.0))
        self._r3 = R3SymbolPosition(limit=_pct("max_symbol_position_pct", 30.0))
        self._r4 = R4SymbolDailyLoss(limit=_pct("symbol_daily_loss_pct", 3.0))
        self._r5 = R5Margin(limit=_pct("max_margin_utilization", 80.0))
        self._r6 = R6SameDirection(limit=_pct("same_dir_exposure_pct", 50.0))
        logger.info("RiskEngine rules updated from RuntimeConfig")

    def get_daily_stats(self) -> dict:
        """Return daily risk stats for WebAPI GET /api/v1/risk/{exchange}."""
        account = self._cache.get_account()
        balance = Decimal(str(account.get("balance", "0")))
        used_margin = Decimal(str(account.get("used_margin", "0")))
        all_pnl = self._cache.get_all_daily_pnl()
        account_daily_pnl = sum(all_pnl.values(), Decimal(0))

        return {
            "node_id": self._node_id,
            "state": self._state.value,
            "halted": self.is_halted,
            "halted_since_ms": self._halted_since_ms,
            "account_balance": str(balance),
            "used_margin": str(used_margin),
            "margin_usage_pct": str(used_margin / balance) if balance > 0 else "0",
            "daily_pnl": str(account_daily_pnl),
            "daily_pnl_pct": str(account_daily_pnl / balance) if balance > 0 else "0",
            "symbol_pnl": {k: str(v) for k, v in all_pnl.items()},
        }

    def get_rule_usage_pct(self) -> dict:
        """Return each rule's current usage as fraction of threshold.

        E.g., R1 daily loss at 80% of limit → {"R1": 0.8, ...}
        """
        account = self._cache.get_account()
        balance = Decimal(str(account.get("balance", "0")))
        if balance <= 0:
            return {}

        used_margin = Decimal(str(account.get("used_margin", "0")))
        all_pnl = self._cache.get_all_daily_pnl()
        account_daily_pnl = sum(all_pnl.values(), Decimal(0))
        daily_loss_pct = abs(account_daily_pnl) / balance if account_daily_pnl < 0 else Decimal(0)

        result = {}
        r1_limit = getattr(self._r1, '_limit', Decimal("0.05"))
        result["R1"] = float(daily_loss_pct / r1_limit) if r1_limit > 0 else 0.0

        r5_limit = getattr(self._r5, '_limit', Decimal("0.8"))
        margin_pct = used_margin / balance
        result["R5"] = float(margin_pct / r5_limit) if r5_limit > 0 else 0.0

        r7_limit = getattr(self._r7, '_limit', Decimal("0"))
        if r7_limit > 0:
            result["R7"] = float(margin_pct / r7_limit)

        return result

    def _publish_alert(self, level: AlertLevel, message: str) -> None:
        """Publish an alert event to the MessageBus."""
        try:
            alert = AlertEvent(
                alert_id=str(uuid.uuid4()),
                level=level,
                exchange=self._node_id,
                message=message,
                ts_event=self._clock.timestamp_ms(),
            )
            self._bus.publish("events.alert", alert)
        except Exception as e:
            logger.warning("Failed to publish alert: %s", e)

    # ---- Position monitoring (second line of defense) ---------------------

    def _on_candle_for_monitoring(self, event) -> None:
        """Monitor open positions on every 1m closed bar.

        Checks R1 (daily loss) and R5 (margin utilization) for active positions.
        If limits breached, emits EXIT SignalEvent to force close.
        Also handles HALTED state recovery when losses retreat to 70% threshold.
        """
        if not hasattr(event, 'is_closed') or not event.is_closed:
            return
        if not hasattr(event, 'close') or not hasattr(event, 'instrument_id'):
            return

        from ztrade.core.events.market import SignalEvent, SignalType

        # Get account state
        account = self._cache.get_account()
        balance = Decimal(str(account.get("balance", "0")))
        if balance <= 0:
            return

        used_margin = Decimal(str(account.get("used_margin", "0")))
        margin_usage_pct = used_margin / balance

        # Check R5: margin utilization
        r5_limit = getattr(self._r5, '_limit', Decimal("0.8"))
        if margin_usage_pct > r5_limit:
            logger.warning(
                "R5 margin limit breached: %.2f%% > %.2f%% — forcing position reductions",
                float(margin_usage_pct * 100), float(r5_limit * 100)
            )
            # Emit EXIT signals for all positions to reduce margin
            for key, pos in self._cache.get_all_positions().items():
                if hasattr(pos, 'is_closed') and pos.is_closed:
                    continue
                if hasattr(pos, 'instrument_id') and hasattr(pos, 'strategy_id'):
                    exit_signal = SignalEvent(
                        event_id=str(uuid.uuid4()),
                        instrument_id=pos.instrument_id,
                        strategy_id=pos.strategy_id,
                        signal_type=SignalType.EXIT,
                        ts_event=self._clock.timestamp_ms(),
                    )
                    self._bus.publish(f"events.signal.{pos.strategy_id}", exit_signal)
                    logger.info(
                        "Auto EXIT emitted for %s %s (margin deleveraging)",
                        pos.strategy_id, pos.instrument_id
                    )

        # Check R1: daily loss with HALTED recovery logic
        all_pnl = self._cache.get_all_daily_pnl()
        account_daily_pnl = sum(all_pnl.values(), Decimal(0))
        daily_loss_pct = abs(account_daily_pnl) / balance if account_daily_pnl < 0 else Decimal(0)
        r1_limit = getattr(self._r1, '_limit', Decimal("0.05"))

        if self._state == EngineState.HALTED:
            # Recovery logic: if loss retreats to 70% of threshold, resume REDUCED mode
            if daily_loss_pct < r1_limit * Decimal("0.7"):
                logger.info(
                    "HALTED recovery: daily loss %.2f%% < 70%% of threshold — resuming REDUCED mode",
                    float(daily_loss_pct * 100)
                )
                self._state = EngineState.READY
                self._halted_since_ms = None
                self._publish_alert(
                    AlertLevel.INFO,
                    f"RiskEngine recovered from HALTED: daily loss {daily_loss_pct:.2%} < 70% threshold",
                )
        else:
            if daily_loss_pct >= r1_limit:
                self._state = EngineState.HALTED
                self._halted_since_ms = self._clock.timestamp_ms()
                self._publish_alert(
                    AlertLevel.CRITICAL,
                    f"RiskEngine HALTED: daily loss {daily_loss_pct:.2%} >= {r1_limit:.2%}",
                )
                logger.error(
                    "R1 daily loss limit breached: %.2f%% >= %.2f%% — HALTING all new opens",
                    float(daily_loss_pct * 100), float(r1_limit * 100)
                )
                # Emit EXIT signals for all positions
                for key, pos in self._cache.get_all_positions().items():
                    if hasattr(pos, 'is_closed') and pos.is_closed:
                        continue
                    if hasattr(pos, 'instrument_id') and hasattr(pos, 'strategy_id'):
                        exit_signal = SignalEvent(
                            event_id=str(uuid.uuid4()),
                            instrument_id=pos.instrument_id,
                            strategy_id=pos.strategy_id,
                            signal_type=SignalType.EXIT,
                            ts_event=self._clock.timestamp_ms(),
                        )
                        self._bus.publish(f"events.signal.{pos.strategy_id}", exit_signal)
                        logger.info(
                            "Auto EXIT emitted for %s %s (daily loss circuit breaker)",
                            pos.strategy_id, pos.instrument_id
                        )

    # ---- Signal handler ---------------------------------------------------

    def _on_signal_event(self, event: SignalEvent) -> None:
        """Entry point for all incoming signals."""
        decision_event = self.evaluate(event)
        topic = f"events.risk_decision.{event.strategy_id}"
        self._bus.publish(topic, decision_event)

    def evaluate(self, event: SignalEvent) -> RiskDecisionEvent:
        """Evaluate a SignalEvent and return a RiskDecisionEvent.

        This is also callable directly (useful for testing).
        """
        # Start tracing for decision logging
        signal_id = event.event_id if hasattr(event, 'event_id') else str(uuid.uuid4())
        self._tracer.start_risk_check(signal_id, event.quantity_hint or Decimal(0))

        # EXIT signals always pass — pass quantity_hint through (may be None/0;
        # ExecutionEngine will resolve actual qty from the position cache)
        st_value = event.signal_type.value if hasattr(event.signal_type, "value") else str(event.signal_type)
        if st_value == "EXIT":
            qty = event.quantity_hint if event.quantity_hint else Decimal(0)
            decision_event = self._approved(event, qty)
            self._tracer.complete_risk_check(decision_event, self._get_risk_snapshot())
            return decision_event

        # HALTED blocks all opens
        if self._state == EngineState.HALTED:
            decision_event = self._rejected(
                event,
                triggered_rules=("R1",),
                reason="RiskEngine is HALTED (daily loss circuit breaker active)",
            )
            self._tracer.record_rule_check(
                signal_id, "R1", "Daily Loss Circuit Breaker", "REJECT",
                threshold="5%", current_value=str(self._get_daily_loss_pct()),
                severity="danger"
            )
            self._tracer.complete_risk_check(decision_event, self._get_risk_snapshot())
            return decision_event

        ctx = self._build_context(event)
        # Calculate quantity only if stop_loss is provided
        if event.quantity_hint:
            qty = event.quantity_hint
        elif event.stop_loss:
            qty = self._sizer.calculate(
                balance=ctx.account_balance,
                entry_price=ctx.entry_price,
                stop_loss=event.stop_loss,
            ) or Decimal(0)
        else:
            qty = Decimal(0)

        if qty <= 0:
            decision_event = self._rejected(
                event,
                triggered_rules=(),
                reason="Calculated quantity is zero or negative",
            )
            self._tracer.complete_risk_check(decision_event, self._get_risk_snapshot())
            return decision_event

        original_qty = qty
        triggered_rules: list[str] = []

        # ---- Phase 1: Reject rules ----------------------------------------
        for rule in (self._r1, self._r4, self._r7, self._r9):
            result = rule.check(qty, ctx)
            # Record rule check for decision logging
            self._tracer.record_rule_check(
                signal_id, rule.rule_id, rule.__class__.__name__, result.outcome.value,
                threshold=getattr(rule, '_limit', None),
                current_value=self._get_rule_current_value(rule.rule_id, ctx),
                original_qty=original_qty if result.outcome == RuleOutcome.REDUCE else None,
                adjusted_qty=result.adjusted_qty if result.outcome == RuleOutcome.REDUCE else None,
                severity="danger" if result.outcome == RuleOutcome.REJECT else "warning" if result.outcome == RuleOutcome.REDUCE else "info"
            )
            if result.outcome == RuleOutcome.REJECT:
                if rule.rule_id == "R1":
                    self._state = EngineState.HALTED
                    self._halted_since_ms = self._clock.timestamp_ms()
                    self._publish_alert(
                        AlertLevel.CRITICAL,
                        f"RiskEngine HALTED by R1: {result.reason}",
                    )
                    logger.error(
                        "RiskEngine HALTED by %s: %s", rule.rule_id, result.reason
                    )
                triggered_rules.append(rule.rule_id)
                decision_event = self._rejected(
                    event,
                    triggered_rules=tuple(triggered_rules),
                    reason=result.reason,
                    original_qty=original_qty,
                )
                self._tracer.complete_risk_check(decision_event, self._get_risk_snapshot())
                return decision_event

        # ---- Phase 2: Reduction rules -------------------------------------
        for rule in (self._r2, self._r3, self._r5, self._r6):
            result = rule.check(
                qty,
                ctx,
                # R2 needs stop_loss passed separately
                **({} if rule.rule_id != "R2" else {"stop_loss": event.stop_loss}),
            )
            # Record rule check for decision logging
            self._tracer.record_rule_check(
                signal_id, rule.rule_id, rule.__class__.__name__, result.outcome.value,
                threshold=getattr(rule, '_limit', None),
                current_value=self._get_rule_current_value(rule.rule_id, ctx),
                original_qty=qty if result.outcome == RuleOutcome.REDUCE else None,
                adjusted_qty=result.adjusted_qty if result.outcome == RuleOutcome.REDUCE else None,
                severity="warning" if result.outcome in (RuleOutcome.REDUCE, RuleOutcome.ALERT) else "info"
            )
            if result.outcome == RuleOutcome.REDUCE:
                triggered_rules.append(rule.rule_id)
                qty = result.adjusted_qty if result.adjusted_qty is not None else qty
                logger.info(
                    "R%s reduced qty to %.6f: %s",
                    rule.rule_id, qty, result.reason
                )

        # ---- Phase 3: Post-reduction minimum value check ------------------
        notional = qty * ctx.entry_price
        if notional < self._min_effective_value:
            decision_event = self._rejected(
                event,
                triggered_rules=tuple(triggered_rules),
                reason=(
                    f"Notional value {notional:.2f} USDT below minimum "
                    f"{self._min_effective_value:.2f} USDT after adjustments"
                ),
                original_qty=original_qty,
            )
            self._tracer.complete_risk_check(decision_event, self._get_risk_snapshot())
            return decision_event

        # ---- Phase 4: Alert-only rules ------------------------------------
        r8_result = self._r8.check(qty, ctx)
        # Record R8 check for decision logging
        self._tracer.record_rule_check(
            signal_id, "R8", "Liquidation Distance", r8_result.outcome.value,
            threshold="20%", current_value=f"{ctx.liquidation_distance_pct:.2%}",
            severity="warning" if r8_result.outcome == RuleOutcome.ALERT else "info"
        )
        if r8_result.outcome == RuleOutcome.ALERT:
            logger.warning("R8 alert: %s", r8_result.reason)
            triggered_rules.append("R8")

        # ---- Approved -------------------------------------------------------
        if triggered_rules:
            decision_event = self._reduced(event, original_qty=original_qty, adjusted_qty=qty,
                                 triggered_rules=tuple(triggered_rules))
        else:
            decision_event = self._approved(event, qty)

        # Complete risk check tracing
        self._tracer.complete_risk_check(decision_event, self._get_risk_snapshot())
        return decision_event

    # ---- Context builder --------------------------------------------------

    def _build_context(self, event: SignalEvent) -> RiskContext:
        account = self._cache.get_account()
        balance = Decimal(str(account.get("balance", "0")))
        used_margin = Decimal(str(account.get("used_margin", "0")))

        symbol_pnl = self._cache.get_symbol_daily_pnl(event.instrument_id)
        all_pnl = self._cache.get_all_daily_pnl()
        account_daily_pnl = sum(all_pnl.values(), Decimal(0))

        # Symbol position value
        positions = self._cache.get_all_positions()
        symbol_pos_value = Decimal(0)
        same_dir_exposure = Decimal(0)
        signal_is_long = event.signal_type == SignalType.LONG

        for pos in positions.values():
            if hasattr(pos, "instrument_id"):
                qty = getattr(pos, "quantity", Decimal(0))
                avg_px = getattr(pos, "avg_entry_price", Decimal(0))
                notional = qty * avg_px
                side = getattr(pos, "side", None)
                if hasattr(side, "value"):
                    side_str = side.value
                else:
                    side_str = str(side)

                if getattr(pos, "instrument_id", None) == event.instrument_id:
                    symbol_pos_value += notional

                is_long_pos = side_str == "LONG"
                if (signal_is_long and is_long_pos) or (not signal_is_long and not is_long_pos):
                    same_dir_exposure += notional

        # Use close price from last candle as entry price approximation
        candles = self._cache.get_candles(event.instrument_id, "1m", n=1)
        if candles:
            entry_price = candles[-1].close
        elif event.stop_loss:
            # Fall back: use stop_loss as floor; entry_price unknown → use 0 (rules handle it)
            entry_price = event.stop_loss
        else:
            entry_price = Decimal(0)

        # Calculate liquidation distance for R8
        liquidation_distance_pct = self._calculate_liquidation_distance(
            event.instrument_id, entry_price
        )

        return RiskContext(
            entry_price=entry_price,
            instrument_id=event.instrument_id,
            account_balance=balance,
            used_margin=used_margin,
            leverage=self._default_leverage,
            account_daily_pnl=account_daily_pnl,
            symbol_daily_pnl=symbol_pnl,
            symbol_position_value=symbol_pos_value,
            same_direction_exposure=same_dir_exposure,
            liquidation_distance_pct=liquidation_distance_pct,
            signal_qty=event.quantity_hint,
            strategy_id=event.strategy_id,
        )

    def _calculate_liquidation_distance(
        self, instrument_id: str, current_price: Decimal
    ) -> Decimal:
        """Calculate distance to liquidation price as percentage.

        For positions with leverage, returns the percentage distance from
        current price to the estimated liquidation price.

        Formula:
            LONG:  liquidation_price = entry_price * (1 - 1/leverage)
                   distance = (current_price - liquidation_price) / current_price
            SHORT: liquidation_price = entry_price * (1 + 1/leverage)
                   distance = (liquidation_price - current_price) / current_price

        Returns:
            Decimal: Distance percentage (1.0 = 100%, safe). Returns Decimal(1) if
            no position or no leverage.
        """
        if current_price <= 0 or self._default_leverage <= 0:
            return Decimal(1)

        # Get current position for this instrument
        positions = self._cache.get_all_positions()
        position = None
        position_side = None
        entry_price = None

        for key, pos in positions.items():
            pos_instrument = (
                pos.get("instrument_id", "") if isinstance(pos, dict)
                else getattr(pos, "instrument_id", "")
            )
            if pos_instrument == instrument_id:
                position = pos
                # Get side
                side = (
                    pos.get("side", "LONG") if isinstance(pos, dict)
                    else getattr(pos, "side", "LONG")
                )
                if hasattr(side, "value"):
                    side = side.value
                position_side = str(side)

                # Get avg entry price
                avg_entry = (
                    pos.get("avg_entry_price", Decimal(0)) if isinstance(pos, dict)
                    else getattr(pos, "avg_entry_price", Decimal(0))
                )
                entry_price = Decimal(str(avg_entry))
                break

        # No position = no liquidation risk
        if position is None or entry_price is None or entry_price <= 0:
            return Decimal(1)

        # Calculate liquidation price
        # Assuming maintenance margin rate of 0.5% (typical for 10x leverage)
        maintenance_margin_rate = Decimal("0.005")
        effective_leverage = Decimal(self._default_leverage)

        try:
            if position_side == "LONG":
                # For LONG: liquidation when margin exhausted
                # Simplified: liq_price = entry / (1 + 1/leverage - mm_rate)
                denominator = Decimal(1) + (Decimal(1) / effective_leverage) - maintenance_margin_rate
                if denominator <= 0:
                    return Decimal(1)
                liquidation_price = entry_price / denominator

                # Distance from current to liquidation
                if current_price <= liquidation_price:
                    return Decimal(0)  # Already at or past liquidation
                distance = (current_price - liquidation_price) / current_price
            else:
                # For SHORT: liquidation when price rises
                # Simplified: liq_price = entry / (1 - 1/leverage + mm_rate)
                denominator = Decimal(1) - (Decimal(1) / effective_leverage) + maintenance_margin_rate
                if denominator <= 0:
                    return Decimal(1)
                liquidation_price = entry_price / denominator

                # Distance from current to liquidation
                if current_price >= liquidation_price:
                    return Decimal(0)  # Already at or past liquidation
                distance = (liquidation_price - current_price) / current_price

            return max(Decimal(0), min(Decimal(1), distance))

        except (ZeroDivisionError, InvalidOperation):
            return Decimal(1)

    # ---- Decision logging helpers ------------------------------------------

    def _get_risk_snapshot(self) -> dict:
        """Get current risk metrics snapshot for decision logging."""
        account = self._cache.get_account()
        balance = Decimal(str(account.get("balance", "0")))
        used_margin = Decimal(str(account.get("used_margin", "0")))
        all_pnl = self._cache.get_all_daily_pnl()
        account_daily_pnl = sum(all_pnl.values(), Decimal(0))

        if balance <= 0:
            balance = Decimal(1)  # Avoid division by zero

        return {
            "account_balance": str(balance),
            "used_margin": str(used_margin),
            "margin_usage_pct": str(used_margin / balance),
            "daily_pnl": str(account_daily_pnl),
            "daily_pnl_pct": str(account_daily_pnl / balance),
            "state": self._state.value,
            "halted": self.is_halted,
        }

    def _get_daily_loss_pct(self) -> Decimal:
        """Calculate current daily loss percentage."""
        account = self._cache.get_account()
        balance = Decimal(str(account.get("balance", "0")))
        if balance <= 0:
            return Decimal(0)
        all_pnl = self._cache.get_all_daily_pnl()
        account_daily_pnl = sum(all_pnl.values(), Decimal(0))
        if account_daily_pnl >= 0:
            return Decimal(0)
        return abs(account_daily_pnl) / balance

    def _get_rule_current_value(self, rule_id: str, ctx: RiskContext) -> str:
        """Get current value for a specific rule for decision logging."""
        if rule_id == "R1":
            return f"{self._get_daily_loss_pct():.2%}"
        elif rule_id in ("R2", "R3", "R4", "R5", "R6"):
            # Return relevant percentage based on rule
            if rule_id == "R5":
                return f"{ctx.used_margin / ctx.account_balance:.2%}" if ctx.account_balance > 0 else "0%"
            elif rule_id == "R6":
                return f"{ctx.same_direction_exposure / ctx.account_balance:.2%}" if ctx.account_balance > 0 else "0%"
            return f"{ctx.symbol_position_value / ctx.account_balance:.2%}" if ctx.account_balance > 0 else "0%"
        elif rule_id == "R7":
            return f"{ctx.leverage}x"
        elif rule_id == "R8":
            return f"{ctx.liquidation_distance_pct:.2%}"
        elif rule_id == "R9":
            return f"{ctx.symbol_position_value / ctx.account_balance:.2%}" if ctx.account_balance > 0 else "0%"
        return ""

    # ---- Event factories --------------------------------------------------

    def _build_snapshot(self, ctx: RiskContext) -> RiskSnapshot:
        balance = ctx.account_balance or Decimal(1)
        return RiskSnapshot(
            account_daily_pnl_pct=ctx.account_daily_pnl / balance,
            symbol_daily_pnl_pct=ctx.symbol_daily_pnl / balance,
            margin_usage_pct=ctx.used_margin / balance,
            same_direction_pct=ctx.same_direction_exposure / balance,
            liquidation_distance_pct=ctx.liquidation_distance_pct,
        )

    def _approved(self, event: SignalEvent, qty: Decimal) -> RiskDecisionEvent:
        ctx = self._build_context(event)
        return RiskDecisionEvent(
            event_id=str(uuid.uuid4()),
            signal_event=event,
            decision=RiskDecision.APPROVED,
            triggered_rules=(),
            original_quantity=qty,
            adjusted_quantity=qty,
            reason="",
            risk_snapshot=self._build_snapshot(ctx),
            ts_event=self._clock.timestamp_ms(),
        )

    def _reduced(
        self,
        event: SignalEvent,
        original_qty: Decimal,
        adjusted_qty: Decimal,
        triggered_rules: tuple,
    ) -> RiskDecisionEvent:
        ctx = self._build_context(event)
        return RiskDecisionEvent(
            event_id=str(uuid.uuid4()),
            signal_event=event,
            decision=RiskDecision.REDUCED,
            triggered_rules=triggered_rules,
            original_quantity=original_qty,
            adjusted_quantity=adjusted_qty,
            reason=f"Quantity reduced by {', '.join(triggered_rules)}",
            risk_snapshot=self._build_snapshot(ctx),
            ts_event=self._clock.timestamp_ms(),
        )

    def _rejected(
        self,
        event: SignalEvent,
        triggered_rules: tuple,
        reason: str,
        original_qty: Optional[Decimal] = None,
    ) -> RiskDecisionEvent:
        ctx = self._build_context(event)
        oq = original_qty or event.quantity_hint or Decimal(0)
        return RiskDecisionEvent(
            event_id=str(uuid.uuid4()),
            signal_event=event,
            decision=RiskDecision.DENIED,
            triggered_rules=triggered_rules,
            original_quantity=oq,
            adjusted_quantity=Decimal(0),
            reason=reason,
            risk_snapshot=self._build_snapshot(ctx),
            ts_event=self._clock.timestamp_ms(),
        )
