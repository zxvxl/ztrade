"""CommandHandler — Redis command queue listener and dispatcher.

Reference: ADR-012 §进程控制方式

Commands arrive as JSON on Redis list key `cmd:{node_id}`.
WebAPI pushes commands via RPUSH; CommandHandler polls with BLPOP.

Supported commands:
  SHUTDOWN  — graceful shutdown (exit 0)
  RESTART   — restart (exit 1, process manager re-launches)
  PAUSE     — suspend signal generation (keep order tracking)
  RESUME    — resume normal operation
  PING      — health check (reply PONG to `cmd:{node_id}:reply`)

Command format:
  {"type": "SHUTDOWN"}
  {"type": "PING", "request_id": "abc123"}

For backtest / no-Redis mode, pass redis_client=None to get a no-op instance.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Callable, Optional

from ztrade.infra.cache import CacheKey

logger = logging.getLogger(__name__)

# Supported command types
CMD_SHUTDOWN = "SHUTDOWN"
CMD_RESTART = "RESTART"
CMD_PAUSE = "PAUSE"
CMD_RESUME = "RESUME"
CMD_PING = "PING"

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
        node_id:      Node identifier (e.g. "binance_live"). For backward
                      compatibility, ``exchange`` is accepted as an alias.
        redis_client: Redis client (redis.Redis). None = no-op mode.
        exchange:     Deprecated alias for node_id (backward compat).
    """

    def __init__(
        self,
        node_id: str | None = None,
        redis_client: Optional[Any] = None,
        *,
        exchange: str | None = None,
    ) -> None:
        # Support legacy exchange= kwarg
        resolved_id = node_id or exchange or "default"
        self._node_id = resolved_id
        self._redis = redis_client
        self._key = CacheKey.cmd(resolved_id)
        self._reply_key = CacheKey.cmd_reply(resolved_id)
        self._handlers: dict[str, list[Callable]] = {}
        self._injected: list[dict] = []  # for testing / no-Redis mode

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

    def _dispatch(self, cmd: dict) -> None:
        cmd_type = cmd.get("type", "").upper()
        handlers = self._handlers.get(cmd_type, [])

        if not handlers:
            logger.warning("CommandHandler: no handler registered for '%s'", cmd_type)
            return

        logger.info("Dispatching command: %s", cmd_type)

        for handler in handlers:
            try:
                handler(cmd)
            except Exception:
                logger.error(
                    "CommandHandler: handler failed for '%s'",
                    cmd_type, exc_info=True,
                )

        # Auto-reply to PING
        if cmd_type == CMD_PING:
            self._send_pong(cmd.get("request_id", ""))

    def _send_pong(self, request_id: str) -> None:
        if self._redis is None:
            return
        try:
            reply = json.dumps({
                "type": "PONG",
                "node_id": self._node_id,
                "request_id": request_id,
            })
            self._redis.rpush(self._reply_key, reply)
        except Exception:
            logger.error("CommandHandler: failed to send PONG", exc_info=True)
