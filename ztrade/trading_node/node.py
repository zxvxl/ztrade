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
from enum import Enum
from typing import Any, Optional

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
        config: Optional[dict] = None,
    ) -> None:
        self._exchange = exchange
        self._mode = mode
        self._redis = redis_client
        self._config = config or {}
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

        # Background threads
        self._heartbeat_thread: Optional[threading.Thread] = None
        self._cmd_thread: Optional[threading.Thread] = None
        self._running = False

    # ---- Public API -------------------------------------------------------

    @property
    def state(self) -> NodeState:
        return self._state

    def start(self) -> None:
        """Run the 5-stage startup sequence; block until RUNNING or raise."""
        logger.info("TradingNode[%s] starting (mode=%s)", self._exchange, self._mode)
        try:
            self._stage1_load_config()
            self._stage2_connect_redis()
            self._stage3_connect_exchange()
            self._stage4_init_engines()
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
        log_level = self._config.get("log_level", "INFO").upper()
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
                redis_client=self._redis, exchange=self._exchange
            )
            logger.info("[Stage 2] Redis connected")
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
        self._cache = Cache(exchange=self._exchange, redis_client=self._redis)

        # Data engine
        self._data_engine = DataEngine(clock=self._clock, bus=self._bus, cache=self._cache)

        # Portfolio
        self._portfolio = Portfolio(clock=self._clock, bus=self._bus, cache=self._cache)

        # Risk engine
        self._risk_engine = RiskEngine(
            clock=self._clock,
            bus=self._bus,
            cache=self._cache,
        )

        # Signal engine
        self._signal_engine = SignalEngine(
            clock=self._clock,
            bus=self._bus,
            cache=self._cache,
        )

        # Executor (paper by default; live would use ExchangeExecutor)
        executor = PaperExecutor(
            clock=self._clock,
            bus=self._bus,
            cache=self._cache,
        )

        order_processor = OrderProcessor(cache=self._cache, bus=self._bus)
        self._execution_engine = ExecutionEngine(
            clock=self._clock,
            bus=self._bus,
            cache=self._cache,
            executor=executor,
            processor=order_processor,
        )

        # Command handler
        self._command_handler = CommandHandler(
            exchange=self._exchange,
            redis_client=self._redis,
        )
        self._register_commands()

        logger.info("[Stage 4] All engines initialised")

    def _stage5_ready(self) -> None:
        """Stage 5: publish SystemReadyEvent, start heartbeat + cmd threads."""
        from ztrade.core.events.system import SystemReadyEvent

        self._running = True
        self._start_heartbeat_thread()
        self._start_cmd_thread()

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
        )

        self._command_handler.register(CMD_SHUTDOWN, self._cmd_shutdown)
        self._command_handler.register(CMD_RESTART, self._cmd_restart)
        self._command_handler.register(CMD_PAUSE, self._cmd_pause)
        self._command_handler.register(CMD_RESUME, self._cmd_resume)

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

    # ---- Background threads -----------------------------------------------

    def _start_heartbeat_thread(self) -> None:
        self._heartbeat_thread = threading.Thread(
            target=self._heartbeat_loop,
            name=f"heartbeat-{self._exchange}",
            daemon=True,
        )
        self._heartbeat_thread.start()

    def _heartbeat_loop(self) -> None:
        state_key = _STATE_KEY_TEMPLATE.format(exchange=self._exchange)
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

    # ---- Shutdown helpers -------------------------------------------------

    def _stop_threads(self, deadline: float) -> None:
        self._running = False
        for t in (self._cmd_thread, self._heartbeat_thread):
            if t and t.is_alive():
                remaining = max(0.0, deadline - time.monotonic())
                t.join(timeout=min(remaining, 3.0))

    def _stop_engines(self, deadline: float) -> None:
        # Stop in reverse init order
        for engine_name, engine in [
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
                state_key = _STATE_KEY_TEMPLATE.format(exchange=self._exchange)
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
