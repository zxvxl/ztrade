"""CommandHandler — Redis command queue listener and dispatcher.

Reference: ADR-012 §进程控制方式, M08_COMMAND_HANDLER.md

Commands arrive as JSON on Redis list key `cmd:{node_id}`.
WebAPI pushes commands via RPUSH; CommandHandler polls with BLPOP.

Supported commands:
  SHUTDOWN       — graceful shutdown (exit 0)
  RESTART        — restart (exit 1, process manager re-launches)
  PAUSE          — suspend signal generation (keep order tracking)
  RESUME         — resume normal operation
  PING           — health check (reply PONG to `cmd:{node_id}:reply`)
  CLOSE_POSITION — manual position close (requires payload.instrument_id)
  STOP_STRATEGY  — stop a running strategy (requires payload.strategy_id)

Command format:
  {"type": "SHUTDOWN"}
  {"type": "PING", "request_id": "abc123"}
  {"type": "CLOSE_POSITION", "payload": {"instrument_id": "BTCUSDT"}, "actor": "user"}

For backtest / no-Redis mode, pass redis_client=None to get a no-op instance.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Callable, Optional

from ztrade.infra.cache import CacheKey

logger = logging.getLogger(__name__)

# Supported command types
CMD_SHUTDOWN = "SHUTDOWN"
CMD_RESTART = "RESTART"
CMD_PAUSE = "PAUSE"
CMD_RESUME = "RESUME"
CMD_PING = "PING"
CMD_CLOSE_POSITION = "CLOSE_POSITION"
CMD_STOP_STRATEGY = "STOP_STRATEGY"

# BLPOP timeout (seconds); set short so the loop stays responsive
_BLPOP_TIMEOUT_S = 1


class CommandHandler:
    """Listens for commands on Redis and dispatches to registered handlers.

    Usage (Live/Paper mode):
        handler = CommandHandler(node_id="binance_live", redis_client=redis)
        handler.register(CMD_SHUTDOWN, node.shutdown)
        handler.register(CMD_PAUSE, node.pause)
        # In the node's main loop:
        while running:
            handler.poll()  # non-blocking check
            time.sleep(0.1)

    Usage (Backtest / test mode):
        handler = CommandHandler(node_id="backtest_paper", redis_client=None)
        # inject commands directly:
        handler.inject({"type": "PAUSE"})

    Args:
        node_id:       Node identifier (e.g. "binance_live"). For backward
                       compatibility, ``exchange`` is accepted as an alias.
        redis_client:  Redis client (redis.Redis). None = no-op mode.
        exchange:      Deprecated alias for node_id (backward compat).
        audit_logger:  Optional AuditLogger instance for command audit trail.
    """

    def __init__(
        self,
        node_id: str | None = None,
        redis_client: Optional[Any] = None,
        *,
        exchange: str | None = None,
        audit_logger: Any | None = None,
    ) -> None:
        # Support legacy exchange= kwarg
        resolved_id = node_id or exchange or "default"
        self._node_id = resolved_id
        self._redis = redis_client
        self._key = CacheKey.cmd(resolved_id)
        self._reply_key = CacheKey.cmd_reply(resolved_id)
        self._handlers: dict[str, list[Callable]] = {}
        self._injected: list[dict] = []  # for testing / no-Redis mode
        self._audit_logger = audit_logger
        self._start_time_ms = int(time.time() * 1000)

        # Internal audit log file (always available, independent of AuditLogger)
        audit_dir = Path("data/audit_logs")
        audit_dir.mkdir(parents=True, exist_ok=True)
        self._audit_path = audit_dir / f"commands_{resolved_id}.jsonl"

    # ---- Handler registration ---------------------------------------------

    def register(self, command_type: str, handler: Callable) -> None:
        """Register a handler for a command type.

        Multiple handlers per type are supported (all called in order).
        """
        if command_type not in self._handlers:
            self._handlers[command_type] = []
        self._handlers[command_type].append(handler)
        logger.debug("Registered handler for command '%s'", command_type)

    # ---- Polling ----------------------------------------------------------

    def poll(self) -> Optional[dict]:
        """Check for one pending command and dispatch it.

        Returns the dispatched command dict, or None if no command was pending.
        This is a non-blocking check (uses LPOP, not BLPOP).
        """
        cmd = self._dequeue()
        if cmd:
            self._dispatch(cmd)
        return cmd

    def poll_blocking(self, timeout_s: int = _BLPOP_TIMEOUT_S) -> Optional[dict]:
        """Block up to timeout_s waiting for a command, then dispatch.

        Used in Live mode background threads.
        """
        if self._redis is None:
            return self.poll()  # fall back to injected queue
        try:
            result = self._redis.blpop(self._key, timeout=timeout_s)
            if result is None:
                return None
            _, raw = result
            cmd = json.loads(raw)
            self._dispatch(cmd)
            return cmd
        except Exception:
            logger.error("CommandHandler: error in poll_blocking", exc_info=True)
            return None

    # ---- Test helpers -----------------------------------------------------

    def inject(self, command: dict) -> None:
        """Inject a command directly (for testing, no-Redis mode)."""
        self._injected.append(command)

    # ---- Internal ---------------------------------------------------------

    def _dequeue(self) -> Optional[dict]:
        """Pop one command from Redis or injected queue."""
        if self._injected:
            return self._injected.pop(0)

        if self._redis is None:
            return None

        try:
            raw = self._redis.lpop(self._key)
            if raw is None:
                return None
            return json.loads(raw)
        except Exception:
            logger.error("CommandHandler: failed to read from Redis", exc_info=True)
            return None

    @staticmethod
    def _validate_cmd(raw: Any) -> dict | None:
        """Validate command structure. Returns parsed dict or None."""
        if not isinstance(raw, dict):
            logger.warning("CommandHandler: command is not a dict: %s", type(raw))
            return None
        if not raw.get("type"):
            logger.warning("CommandHandler: command missing 'type' field: %s", raw)
            return None
        return raw

    def _dispatch(self, cmd: dict) -> None:
        validated = self._validate_cmd(cmd)
        if validated is None:
            self._audit_log("INVALID", cmd, result="rejected")
            return

        cmd_type = validated.get("type", "").upper()
        handlers = self._handlers.get(cmd_type, [])

        if not handlers:
            logger.warning("CommandHandler: no handler registered for '%s'", cmd_type)
            self._audit_log(cmd_type, validated, result="no_handler")
            return

        logger.info(
            "Dispatching command: %s (actor=%s, reason=%s)",
            cmd_type,
            validated.get("actor", "system"),
            validated.get("reason", ""),
        )

        result = "success"
        for handler in handlers:
            try:
                handler(validated)
            except Exception:
                result = "error"
                logger.error(
                    "CommandHandler: handler failed for '%s'",
                    cmd_type, exc_info=True,
                )

        # Audit log
        self._audit_log(cmd_type, validated, result=result)

        # Auto-reply to PING
        if cmd_type == CMD_PING:
            self._send_pong(validated.get("request_id", ""))

    def _send_pong(self, request_id: str) -> None:
        """Reply PONG with system status snapshot to reply queue."""
        if self._redis is None:
            return
        try:
            now_ms = int(time.time() * 1000)
            reply = json.dumps({
                "type": "PONG",
                "node_id": self._node_id,
                "request_id": request_id,
                "state": "RUNNING",
                "ts": now_ms,
                "uptime_s": (now_ms - self._start_time_ms) // 1000,
            })
            self._redis.rpush(self._reply_key, reply)
        except Exception:
            logger.error("CommandHandler: failed to send PONG", exc_info=True)

    def _audit_log(self, cmd_type: str, cmd: dict, result: str = "success") -> None:
        """Record command audit log to JSONL file and optional AuditLogger."""
        record = {
            "ts": int(time.time() * 1000),
            "ts_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "event_type": "COMMAND",
            "data": {
                "command_type": cmd_type,
                "actor": cmd.get("actor", "system"),
                "reason": cmd.get("reason", ""),
                "node_id": self._node_id,
                "payload": cmd.get("payload", {}),
                "request_id": cmd.get("request_id", ""),
                "result": result,
            },
        }
        # Write to JSONL file
        try:
            with open(self._audit_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, default=str) + "\n")
        except Exception:
            logger.warning("Failed to write command audit log", exc_info=True)

        # Also write to injected AuditLogger if available
        if self._audit_logger is not None:
            try:
                self._audit_logger.log(
                    action=cmd_type,
                    actor=cmd.get("actor", "system"),
                    payload=cmd.get("payload", {}),
                    result=result,
                    reason=cmd.get("reason", ""),
                    request_id=cmd.get("request_id", ""),
                )
            except Exception:
                logger.warning("AuditLogger.log() failed", exc_info=True)
