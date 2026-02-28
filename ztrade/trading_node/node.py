"""TradingNode — main process orchestrator for Live / Paper mode.

Reference: ADR-012 §TradingNode 生命周期, SYSTEM_ARCHITECTURE_v7.md §5

State machine:
    STARTING → RUNNING ↔ DEGRADED → STOPPING → STOPPED
                                              → FAILED

5-stage startup (any failure → FAILED):
    Stage 1: load_config       — validate config, init Logger
    Stage 2: connect_redis     — Redis client + state sync
    Stage 3: connect_exchange  — WebSocket connectivity
    Stage 4: init_engines      — wire all engines in dependency order
    Stage 5: ready             — emit SystemReadyEvent, start heartbeat

Heartbeat:
    Every 10 s: HSET state:{exchange} heartbeat <epoch_ms>
    Missed >30 s → external monitor restarts process.

Graceful shutdown:
    Total timeout 45 s.  Engines stopped in reverse init order.
    On timeout → exit(1) (process manager re-launches).
"""

from __future__ import annotations

import logging
import sys
import threading
import time
import uuid
from datetime import datetime, timezone, timedelta
from enum import Enum
from typing import Any, Optional

from ztrade.core.config import TradingConfig
from ztrade.core.node_id import make_node_id
from ztrade.infra.log_config import setup_logging

logger = logging.getLogger(__name__)

# Heartbeat interval / liveness threshold
_HEARTBEAT_INTERVAL_S = 10
_STATE_KEY_TEMPLATE = "state:{exchange}"

# Shutdown total timeout
_SHUTDOWN_TIMEOUT_S = 45


class NodeState(str, Enum):
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    DEGRADED = "DEGRADED"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"
    FAILED = "FAILED"


class TradingNode:
    """Orchestrates all engines for a single exchange in Live or Paper mode.

    Args:
        exchange:       Exchange identifier (e.g. "binance").
        mode:           "live" or "paper".
        redis_client:   Configured redis.Redis instance (None → no Redis).
        config:         Arbitrary config dict passed to engines (optional).
    """

    def __init__(
        self,
        exchange: str,
        mode: str = "paper",
        redis_client: Optional[Any] = None,
        config: Optional[TradingConfig] = None,
    ) -> None:
        self._exchange = exchange
        self._mode = mode
        self._node_id = make_node_id(exchange, mode)
        self._redis = redis_client
        self._config = config or TradingConfig()
        self._state = NodeState.STARTING

        # Engines — populated during init_engines stage
        self._bus = None
        self._cache = None
        self._clock = None
        self._state_manager = None
        self._data_engine = None
        self._portfolio = None
        self._risk_engine = None
        self._signal_engine = None
        self._execution_engine = None
        self._connection_manager = None
        self._command_handler = None
        self._protection_engine = None
        self._md_adapter = None       # OKX/live market data adapter
        self._runtime_config = None   # RuntimeConfig for hot-reload
        self._decision_store = None   # DecisionStore for traceability

        # Background threads
        self._heartbeat_thread: Optional[threading.Thread] = None
        self._cmd_thread: Optional[threading.Thread] = None
        self._daily_reset_thread: Optional[threading.Thread] = None
        self._running = False
        self._start_time: Optional[float] = None  # epoch seconds when start() called

    # ---- Public API -------------------------------------------------------

    @property
    def node_id(self) -> str:
        return self._node_id

    @property
    def state(self) -> NodeState:
        return self._state

    def start(self) -> None:
        """Run the 5-stage startup sequence; block until RUNNING or raise."""
        self._start_time = time.time()
        logger.info("TradingNode[%s] starting (mode=%s)", self._exchange, self._mode)
        try:
            self._stage1_load_config()
            self._stage2_connect_redis()
            self._stage3_connect_exchange()
            self._stage4_init_engines()
            self._restore_positions()
            self._stage5_ready()
        except Exception:
            self._transition(NodeState.FAILED)
            logger.critical(
                "TradingNode[%s] startup failed", self._exchange, exc_info=True
            )
            raise

    def run(self) -> None:
        """Start the node and block until shutdown is requested."""
        self.start()
        logger.info("TradingNode[%s] entering main loop", self._exchange)
        try:
            while self._running:
                # Command polling (non-blocking) is done in _cmd_thread.
                # Main thread sleeps here; heartbeat in _heartbeat_thread.
                time.sleep(0.5)
        finally:
            self.stop()

    def stop(self, reason: str = "requested") -> None:
        """Graceful shutdown with 45 s total timeout."""
        if self._state in (NodeState.STOPPED, NodeState.FAILED, NodeState.STOPPING):
            return
        self._transition(NodeState.STOPPING)
        logger.info("TradingNode[%s] stopping: %s", self._exchange, reason)
        self._running = False

        deadline = time.monotonic() + _SHUTDOWN_TIMEOUT_S

        self._stop_threads(deadline)
        self._stop_engines(deadline)
        self._flush_state()

        if time.monotonic() <= deadline:
            self._transition(NodeState.STOPPED)
            logger.info("TradingNode[%s] stopped cleanly", self._exchange)
        else:
            logger.error(
                "TradingNode[%s] shutdown timed out — forcing exit", self._exchange
            )
            sys.exit(1)

    # ---- Stage implementations --------------------------------------------

    def _stage1_load_config(self) -> None:
        """Stage 1: validate config, initialise logger level."""
        log_level = self._config.log_level.upper()
        setup_logging(level=log_level, json_format=getattr(self._config, 'log_json', False))
        logging.getLogger("ztrade").setLevel(getattr(logging, log_level, logging.INFO))
        logger.info("[Stage 1] Config loaded (exchange=%s)", self._exchange)

    def _stage2_connect_redis(self) -> None:
        """Stage 2: verify Redis connectivity and initialise StateManager."""
        from ztrade.infra.state_manager import NullStateManager, RedisStateManager

        if self._redis is not None:
            try:
                self._redis.ping()
            except Exception as exc:
                raise RuntimeError("Redis ping failed") from exc
            self._state_manager = RedisStateManager(
                redis_client=self._redis
            )
            logger.info("[Stage 2] Redis connected")

            # Recover cached state from Redis after reconnect
            from ztrade.infra.cache import Cache
            if self._cache is None:
                self._cache = Cache(node_id=self._node_id, redis_client=self._redis)
            stats = self._cache.recover_from_redis(self._node_id)
            logger.info(
                "[Stage 2] State recovered from Redis: positions=%d, orders=%d, account=%s",
                stats["positions"], stats["orders"], stats["account"],
            )
        else:
            self._state_manager = NullStateManager()
            logger.info("[Stage 2] Redis not configured — NullStateManager")

    def _stage3_connect_exchange(self) -> None:
        """Stage 3: set up ConnectionManager (actual WS connects later, in engines)."""
        from ztrade.infra.connection_manager import ConnectionManager

        self._connection_manager = ConnectionManager(
            on_degraded=self._on_degraded,
            on_recovered=self._on_recovered,
        )
        if self._redis is not None:
            self._connection_manager.on_redis_connected()
        logger.info("[Stage 3] ConnectionManager initialised")

    def _stage4_init_engines(self) -> None:
        """Stage 4: wire all engines in dependency order."""
        from datetime import datetime, timezone

        from ztrade.backtest.fee_model import MakerTakerFeeModel
        from ztrade.backtest.fill_model import SlippageFillModel
        from ztrade.data.data_engine import DataEngine
        from ztrade.execution.execution_engine import ExecutionEngine
        from ztrade.execution.paper_executor import PaperExecutor
        from ztrade.execution.order_processor import OrderProcessor
        from ztrade.infra.cache import Cache
        from ztrade.infra.clock import SystemClock
        from ztrade.infra.command_handler import CommandHandler
        from ztrade.infra.message_bus import LiveMessageBus as MessageBus
        from ztrade.portfolio.portfolio import Portfolio
        from ztrade.risk.risk_engine import RiskEngine
        from ztrade.signal.signal_engine import SignalEngine

        # Core infra
        self._clock = SystemClock()
        self._bus = MessageBus()
        self._cache = Cache(node_id=self._node_id, redis_client=self._redis)

        # Runtime config (hot-reload of risk parameters without restart)
        from ztrade.infra.runtime_config import RuntimeConfig
        self._runtime_config = RuntimeConfig(
            redis_client=self._redis,
            node_id=self._node_id,
        )

        # Data engine
        self._data_engine = DataEngine(
            clock=self._clock, bus=self._bus, cache=self._cache,
            node_id=self._node_id, redis_client=self._redis,
        )

        # Portfolio
        self._portfolio = Portfolio(clock=self._clock, bus=self._bus, cache=self._cache)

        # Decision store (SQLite WAL — used by Signal, Risk, Execution engines)
        from ztrade.infra.decision_store import DecisionStore
        self._decision_store = DecisionStore(
            db_path=f"data/decisions_{self._node_id}.db",
            node_id=self._node_id,
        )

        # Risk engine (with decision store for risk check tracing)
        self._risk_engine = RiskEngine(
            clock=self._clock,
            bus=self._bus,
            cache=self._cache,
            runtime_config=self._runtime_config,
            decision_store=self._decision_store,
            node_id=self._node_id,
        )

        # Signal engine (with RiskEngine and Portfolio for R0 filter chain)
        self._signal_engine = SignalEngine(
            clock=self._clock,
            bus=self._bus,
            cache=self._cache,
            node_id=self._node_id,
            decision_store=self._decision_store,
            risk_engine=self._risk_engine,
            portfolio=self._portfolio,
        )

        # ── Executor: use registry — zero changes needed when adding new exchanges ──
        from ztrade.adapters.registry import get_registry
        _registry = get_registry()

        live_executor = _registry.create_executor(
            exchange=self._exchange,
            mode=self._mode,
            config=self._config.model_dump(),
        )
        if live_executor is not None:
            executor = live_executor
            logger.info(
                "[Stage 4] Using %s live executor", self._exchange.upper()
            )
        else:
            executor = PaperExecutor(
                clock=self._clock,
                cache=self._cache,
                connection_manager=self._connection_manager,
            )
            logger.info("[Stage 4] Using PaperExecutor (%s mode)", self._mode)

        # ── Market data adapter: use registry ────────────────────────────────
        self._md_adapter = _registry.create_md_adapter(
            exchange=self._exchange,
            mode=self._mode,
            symbols=self._config.symbols,
            data_engine=self._data_engine,
            connection_manager=self._connection_manager,
            config=self._config.model_dump(),
        )
        if self._md_adapter is not None:
            self._md_adapter.start()
            logger.info(
                "[Stage 4] %s MD adapter started for %s",
                self._exchange.upper(),
                self._config.symbols,
            )

        order_processor = OrderProcessor(cache=self._cache, bus=self._bus)
        self._execution_engine = ExecutionEngine(
            clock=self._clock,
            bus=self._bus,
            cache=self._cache,
            executor=executor,
            processor=order_processor,
            node_id=self._node_id,
            decision_store=self._decision_store,
        )

        # Protection engine (dual-layer stop loss)
        from ztrade.risk.protection_engine import ProtectionEngine
        self._protection_engine = ProtectionEngine(
            clock=self._clock,
            bus=self._bus,
            cache=self._cache,
            execution_engine=self._execution_engine,
            node_id=self._node_id,
            redis_client=self._redis,
            decision_store=self._decision_store,
        )
        logger.info("[Stage 4] ProtectionEngine initialised")

        # Audit logger (JSONL file for command traceability)
        from ztrade.infra.audit_logger import AuditLogger
        self._audit_logger = AuditLogger(
            log_dir="data/audit_logs", node_id=self._node_id,
        )

        # Command handler
        self._command_handler = CommandHandler(
            node_id=self._node_id,
            redis_client=self._redis,
            audit_logger=self._audit_logger,
        )
        self._register_commands()

        # AI autonomy layer (optional — degrades gracefully without config)
        self._ai_autonomy = None
        try:
            from ztrade.ai.autonomy_engine import AIAutonomyEngine
            self._ai_autonomy = AIAutonomyEngine(
                clock=self._clock,
                bus=self._bus,
                cache=self._cache,
                risk_engine=self._risk_engine,
                signal_engine=self._signal_engine,
                command_handler=self._command_handler,
                config=self._config.model_dump(),
            )
        except Exception:
            logger.warning("AIAutonomyEngine failed to initialise — AI layer disabled", exc_info=True)

        self._register_strategies()

        logger.info("[Stage 4] All engines initialised")

    def _register_strategies(self) -> None:
        """Dynamically load and register strategies from config."""
        import importlib
        from decimal import Decimal

        strategies_cfg = self._config.strategies
        symbols = self._config.symbols

        for entry in strategies_cfg:
            cls_path = entry["class"]
            params = dict(entry.get("params", {}))

            # Convert stop_pct to Decimal if present
            if "stop_pct" in params:
                params["stop_pct"] = Decimal(str(params["stop_pct"]))

            # Dynamic import
            module_path, class_name = cls_path.rsplit(".", 1)
            module = importlib.import_module(module_path)
            cls = getattr(module, class_name)

            for symbol in symbols:
                strategy = cls(clock=self._clock, instrument_id=symbol, **params)
                self._signal_engine.register_strategy(strategy)
                logger.info(
                    "[Stage 4] Registered strategy %s for %s",
                    strategy.strategy_id, symbol,
                )

    def _restore_positions(self) -> None:
        """Notify engines about positions recovered from Redis.

        After restart, cache may contain open positions loaded from Redis,
        but downstream engines (RiskEngine, ProtectionEngine) are unaware.
        This publishes PositionOpened events so they can update their state.
        """
        import uuid
        from decimal import Decimal
        from ztrade.core.events.position import PositionOpened

        all_positions = self._cache.get_all_positions()
        restored = 0
        for key, pos in all_positions.items():
            # Position can be a Position object or a dict (from Redis recovery)
            is_closed = getattr(pos, "is_closed", None)
            if is_closed is None:
                is_closed = pos.get("is_closed", "False") if isinstance(pos, dict) else False
                if isinstance(is_closed, str):
                    is_closed = is_closed.lower() == "true"
            if is_closed:
                continue

            # Extract fields — handle both Position objects and dicts
            if isinstance(pos, dict):
                instrument_id = pos.get("instrument_id", "")
                strategy_id = pos.get("strategy_id", "")
                side = pos.get("side", "LONG")
                quantity = pos.get("quantity", "0")
                avg_entry = pos.get("avg_entry_price", "0")
                position_id = pos.get("position_id", key)
            else:
                instrument_id = getattr(pos, "instrument_id", "")
                strategy_id = getattr(pos, "strategy_id", "")
                side = getattr(pos, "side", "LONG")
                if hasattr(side, "value"):
                    side = side.value
                quantity = getattr(pos, "quantity", 0)
                avg_entry = getattr(pos, "avg_entry_price", 0)
                position_id = getattr(pos, "position_id", key)

            if not instrument_id:
                continue

            ts = self._clock.timestamp_ms()
            event = PositionOpened(
                event_id=str(uuid.uuid4()),
                position_id=position_id,
                instrument_id=instrument_id,
                strategy_id=strategy_id,
                ts_event=ts,
                ts_init=ts,
                side=str(side),
                quantity=Decimal(str(quantity)),
                avg_entry_price=Decimal(str(avg_entry)),
            )
            self._bus.publish(f"events.position.{strategy_id}", event)
            restored += 1

        if restored:
            logger.warning(
                "[Restore] %d open positions restored from Redis "
                "(UNPROTECTED — manual review required)",
                restored,
            )
        else:
            logger.info("[Restore] No open positions to restore")

    def _stage5_ready(self) -> None:
        """Stage 5: publish SystemReadyEvent, start heartbeat + cmd threads."""
        from ztrade.core.events.system import SystemReadyEvent

        self._running = True
        self._start_heartbeat_thread()
        self._start_cmd_thread()
        self._start_daily_reset_thread()

        event = SystemReadyEvent(
            exchange=self._exchange,
            ts_event=self._clock.timestamp_ms(),
        )
        self._bus.publish("events.system", event)
        self._transition(NodeState.RUNNING)
        logger.info("[Stage 5] TradingNode RUNNING")

    # ---- Command registration ---------------------------------------------

    def _register_commands(self) -> None:
        from ztrade.infra.command_handler import (
            CMD_PAUSE, CMD_RESUME, CMD_RESTART, CMD_SHUTDOWN,
            CMD_CLOSE_POSITION, CMD_STOP_STRATEGY,
        )

        self._command_handler.register(CMD_SHUTDOWN, self._cmd_shutdown)
        self._command_handler.register(CMD_RESTART, self._cmd_restart)
        self._command_handler.register(CMD_PAUSE, self._cmd_pause)
        self._command_handler.register(CMD_RESUME, self._cmd_resume)
        self._command_handler.register(CMD_CLOSE_POSITION, self._cmd_close_position)
        self._command_handler.register(CMD_STOP_STRATEGY, self._cmd_stop_strategy)

    def _cmd_shutdown(self, cmd: dict) -> None:
        logger.info("Received SHUTDOWN command")
        threading.Thread(target=self.stop, kwargs={"reason": "SHUTDOWN command"},
                         daemon=True).start()

    def _cmd_restart(self, cmd: dict) -> None:
        logger.info("Received RESTART command — exiting with code 1 for restart")
        self._running = False
        sys.exit(1)

    def _cmd_pause(self, cmd: dict) -> None:
        logger.info("Received PAUSE command — suspending signal generation")
        if self._signal_engine:
            self._signal_engine.pause()

    def _cmd_resume(self, cmd: dict) -> None:
        logger.info("Received RESUME command — resuming signal generation")
        if self._signal_engine:
            self._signal_engine.resume()

    def _cmd_close_position(self, cmd: dict) -> None:
        """Handle CLOSE_POSITION command. Reads from payload or top-level (compat)."""
        payload = cmd.get("payload", cmd)
        instrument_id = payload.get("instrument_id", "")
        strategy_id = payload.get("strategy_id")
        reason = cmd.get("reason", "manual")
        logger.info(
            "Received CLOSE_POSITION command: %s strategy=%s reason=%s (actor=%s)",
            instrument_id, strategy_id, reason, cmd.get("actor", "system"),
        )
        if not instrument_id:
            logger.warning("CLOSE_POSITION: missing instrument_id")
            return
        if self._execution_engine:
            self._execution_engine.close_position(
                instrument_id=instrument_id,
                strategy_id=strategy_id,
                reason=reason,
            )

    def _cmd_stop_strategy(self, cmd: dict) -> None:
        """Handle STOP_STRATEGY command. Reads from payload or top-level (compat)."""
        payload = cmd.get("payload", cmd)
        strategy_id = payload.get("strategy_id", "")
        logger.info(
            "Received STOP_STRATEGY command: %s (actor=%s)",
            strategy_id, cmd.get("actor", "system"),
        )
        if not strategy_id:
            logger.warning("STOP_STRATEGY: missing strategy_id")
            return
        if self._signal_engine:
            if hasattr(self._signal_engine, "stop_strategy"):
                self._signal_engine.stop_strategy(strategy_id)
            else:
                self._signal_engine.unregister_strategy(strategy_id)

    # ---- Background threads -----------------------------------------------

    def _start_heartbeat_thread(self) -> None:
        self._heartbeat_thread = threading.Thread(
            target=self._heartbeat_loop,
            name=f"heartbeat-{self._exchange}",
            daemon=True,
        )
        self._heartbeat_thread.start()

    def _heartbeat_loop(self) -> None:
        from ztrade.infra.cache import CacheKey
        state_key = CacheKey.state(self._node_id)
        while self._running:
            try:
                if self._redis is not None:
                    ts = self._clock.timestamp_ms()
                    self._redis.hset(state_key, "heartbeat", ts)
                    self._redis.hset(state_key, "state", self._state.value)
                    # Connection snapshot
                    if self._connection_manager:
                        snap = self._connection_manager.snapshot()
                        for k, v in snap.items():
                            self._redis.hset(state_key, k, v)
            except Exception:
                logger.warning("Heartbeat write failed", exc_info=True)
            time.sleep(_HEARTBEAT_INTERVAL_S)

    def _start_cmd_thread(self) -> None:
        self._cmd_thread = threading.Thread(
            target=self._cmd_loop,
            name=f"commands-{self._exchange}",
            daemon=True,
        )
        self._cmd_thread.start()

    def _cmd_loop(self) -> None:
        while self._running:
            try:
                self._command_handler.poll_blocking(timeout_s=1)
            except Exception:
                logger.error("Command loop error", exc_info=True)
                time.sleep(1)

    def _start_daily_reset_thread(self) -> None:
        self._daily_reset_thread = threading.Thread(
            target=self._daily_reset_loop,
            name=f"daily-reset-{self._exchange}",
            daemon=True,
        )
        self._daily_reset_thread.start()

    def _daily_reset_loop(self) -> None:
        """Sleep until next UTC midnight, then call risk_engine.reset_daily_state()."""
        while self._running:
            now = datetime.now(timezone.utc)
            tomorrow = (now + timedelta(days=1)).replace(
                hour=0, minute=0, second=5, microsecond=0
            )
            sleep_s = (tomorrow - now).total_seconds()
            # Wake up every 60 s to respect _running flag
            slept = 0.0
            while slept < sleep_s and self._running:
                chunk = min(60.0, sleep_s - slept)
                time.sleep(chunk)
                slept += chunk
            if not self._running:
                break
            if datetime.now(timezone.utc).hour == 0:
                if self._risk_engine is not None:
                    try:
                        self._risk_engine.reset_daily_state()
                        logger.info(
                            "TradingNode[%s] daily risk state reset (UTC midnight)",
                            self._exchange,
                        )
                    except Exception:
                        logger.warning("Daily risk reset failed", exc_info=True)

    # ---- Shutdown helpers -------------------------------------------------

    def _stop_threads(self, deadline: float) -> None:
        self._running = False
        for t in (self._cmd_thread, self._heartbeat_thread, self._daily_reset_thread):
            if t and t.is_alive():
                remaining = max(0.0, deadline - time.monotonic())
                t.join(timeout=min(remaining, 3.0))

    def _stop_engines(self, deadline: float) -> None:
        # Stop in reverse init order (AI layer first, then trading engines)
        for engine_name, engine in [
            ("ai_autonomy", self._ai_autonomy),
            ("protection_engine", self._protection_engine),
            ("md_adapter", self._md_adapter),
            ("execution_engine", self._execution_engine),
            ("signal_engine", self._signal_engine),
            ("risk_engine", self._risk_engine),
            ("portfolio", self._portfolio),
            ("data_engine", self._data_engine),
        ]:
            if engine is None:
                continue
            stop_fn = getattr(engine, "stop", None)
            if callable(stop_fn):
                try:
                    stop_fn()
                    logger.debug("Stopped %s", engine_name)
                except Exception:
                    logger.warning("Error stopping %s", engine_name, exc_info=True)
            if time.monotonic() > deadline:
                logger.warning("Shutdown deadline exceeded while stopping %s", engine_name)
                return

    def _flush_state(self) -> None:
        if self._redis is not None:
            try:
                from ztrade.infra.cache import CacheKey
                state_key = CacheKey.state(self._node_id)
                self._redis.hset(state_key, "state", NodeState.STOPPED.value)
                self._redis.hset(state_key, "heartbeat", self._clock.timestamp_ms()
                                 if self._clock else int(time.time() * 1000))
            except Exception:
                logger.warning("Failed to flush final state to Redis", exc_info=True)

    # ---- Degraded callbacks -----------------------------------------------

    def _on_degraded(self, reason: str) -> None:
        if self._state == NodeState.RUNNING:
            self._transition(NodeState.DEGRADED)
            logger.warning("TradingNode DEGRADED: %s", reason)
            self._publish_alert("DEGRADED: " + reason, level="WARNING")

    def _on_recovered(self) -> None:
        if self._state == NodeState.DEGRADED:
            self._transition(NodeState.RUNNING)
            logger.info("TradingNode recovered → RUNNING")
            self._publish_alert("All connections recovered", level="INFO")

    def _publish_alert(self, message: str, level: str = "WARNING") -> None:
        from ztrade.core.events.system import AlertEvent, AlertLevel

        if self._bus is None or self._clock is None:
            return
        try:
            alert = AlertEvent(
                alert_id=str(uuid.uuid4()),
                level=AlertLevel(level),
                exchange=self._exchange,
                message=message,
                ts_event=self._clock.timestamp_ms(),
            )
            self._bus.publish("events.system.alert", alert)
        except Exception:
            logger.warning("Failed to publish alert", exc_info=True)

    # ---- Internal helpers -------------------------------------------------

    def _transition(self, new_state: NodeState) -> None:
        old = self._state
        self._state = new_state
        logger.info(
            "TradingNode[%s] state: %s → %s", self._exchange, old.value, new_state.value
        )
