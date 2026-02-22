"""AIActuator — 3-tier permission dispatch with timeout state machine.

TIER_1 (AUTO):    execute immediately, no approval
TIER_2 (NOTIFY):  send Telegram notification, auto-APPROVE after 5 min
TIER_3 (REQUIRE): send Telegram approval request, auto-REJECT after 30 min
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Optional

from ztrade.ai.analyzer import ActionRecommendation

logger = logging.getLogger(__name__)

# Timeouts
TIER_2_TIMEOUT_S = 300    # 5 minutes → auto-approve
TIER_3_TIMEOUT_S = 1800   # 30 minutes → auto-reject


class ActionStatus(str, Enum):
    PENDING  = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXPIRED  = "EXPIRED"
    EXECUTED = "EXECUTED"


@dataclass
class PendingAction:
    action_id: str
    tier: int
    action_type: str
    parameters: dict
    reasoning: str
    anomaly_type: str
    created_at: float         # monotonic time
    timeout_s: float
    auto_approve_on_timeout: bool   # True for TIER_2, False for TIER_3
    status: ActionStatus = ActionStatus.PENDING

    def is_expired(self) -> bool:
        return time.monotonic() - self.created_at > self.timeout_s

    def age_s(self) -> float:
        return time.monotonic() - self.created_at


class AIActuator:
    """Dispatches AI recommendations through a 3-tier permission model."""

    def __init__(
        self,
        command_handler: Optional[Any] = None,
        telegram_bot: Optional[Any] = None,
        audit_log: Optional[Any] = None,
        exchange: str = "unknown",
    ) -> None:
        self._cmd = command_handler
        self._bot = telegram_bot
        self._audit = audit_log
        self._exchange = exchange

        self._pending: dict[str, PendingAction] = {}   # action_id → PendingAction
        self._lock = threading.Lock()

        # Start background timeout checker
        self._running = True
        self._timer = threading.Thread(
            target=self._timeout_loop,
            name="actuator-timeout",
            daemon=True,
        )
        self._timer.start()

    # ---- Public API -------------------------------------------------------

    def dispatch(self, rec: ActionRecommendation) -> str:
        """Dispatch a recommendation. Returns action_id."""
        action_id = str(uuid.uuid4())[:8]
        self._log("recommendation_received", {
            "action_id": action_id, "tier": rec.tier,
            "action_type": rec.action_type, "reasoning": rec.reasoning,
        })

        if rec.tier == 1:
            self._execute_tier1(action_id, rec)
        elif rec.tier == 2:
            self._enqueue_tier2(action_id, rec)
        elif rec.tier == 3:
            self._enqueue_tier3(action_id, rec)
        else:
            logger.warning("Unknown tier %d — treating as TIER_1", rec.tier)
            self._execute_tier1(action_id, rec)

        return action_id

    def approve(self, action_id: str) -> bool:
        """Manually approve a pending action (called from Telegram callback)."""
        with self._lock:
            action = self._pending.get(action_id)
            if action is None or action.status != ActionStatus.PENDING:
                return False
            action.status = ActionStatus.APPROVED
        self._execute_approved(action)
        return True

    def reject(self, action_id: str, reason: str = "manual") -> bool:
        """Manually reject a pending action."""
        with self._lock:
            action = self._pending.get(action_id)
            if action is None or action.status != ActionStatus.PENDING:
                return False
            action.status = ActionStatus.REJECTED
        self._log("action_rejected", {"action_id": action_id, "reason": reason})
        logger.info("Action %s rejected: %s", action_id, reason)
        return True

    def pending_actions(self) -> list[PendingAction]:
        with self._lock:
            return [a for a in self._pending.values() if a.status == ActionStatus.PENDING]

    def all_actions(self) -> list[PendingAction]:
        with self._lock:
            return list(self._pending.values())

    def stop(self) -> None:
        self._running = False

    # ---- Tier execution ---------------------------------------------------

    def _execute_tier1(self, action_id: str, rec: ActionRecommendation) -> None:
        """TIER_1: execute immediately without approval."""
        action = PendingAction(
            action_id=action_id, tier=1,
            action_type=rec.action_type, parameters=rec.parameters,
            reasoning=rec.reasoning, anomaly_type=rec.anomaly_type,
            created_at=time.monotonic(), timeout_s=0,
            auto_approve_on_timeout=False, status=ActionStatus.APPROVED,
        )
        with self._lock:
            self._pending[action_id] = action
        self._run_action(action)

    def _enqueue_tier2(self, action_id: str, rec: ActionRecommendation) -> None:
        """TIER_2: notify via Telegram, auto-approve after 5 min."""
        action = PendingAction(
            action_id=action_id, tier=2,
            action_type=rec.action_type, parameters=rec.parameters,
            reasoning=rec.reasoning, anomaly_type=rec.anomaly_type,
            created_at=time.monotonic(), timeout_s=TIER_2_TIMEOUT_S,
            auto_approve_on_timeout=True,
        )
        with self._lock:
            self._pending[action_id] = action
        self._notify(action, require_approval=False)
        logger.info("TIER_2 action %s enqueued (auto-approve in %ds)", action_id, TIER_2_TIMEOUT_S)

    def _enqueue_tier3(self, action_id: str, rec: ActionRecommendation) -> None:
        """TIER_3: send approval request, auto-reject after 30 min."""
        action = PendingAction(
            action_id=action_id, tier=3,
            action_type=rec.action_type, parameters=rec.parameters,
            reasoning=rec.reasoning, anomaly_type=rec.anomaly_type,
            created_at=time.monotonic(), timeout_s=TIER_3_TIMEOUT_S,
            auto_approve_on_timeout=False,
        )
        with self._lock:
            self._pending[action_id] = action
        self._notify(action, require_approval=True)
        logger.info("TIER_3 action %s enqueued (reject if no approval in %ds)", action_id, TIER_3_TIMEOUT_S)

    # ---- Action execution -------------------------------------------------

    def _execute_approved(self, action: PendingAction) -> None:
        action.status = ActionStatus.APPROVED
        self._run_action(action)

    def _run_action(self, action: PendingAction) -> None:
        """Dispatch to the appropriate command handler."""
        logger.info(
            "Executing action %s: %s (tier=%d)",
            action.action_id, action.action_type, action.tier,
        )
        try:
            if action.action_type == "PAUSE_STRATEGY":
                if self._cmd:
                    self._cmd.inject({"type": "PAUSE", "reason": "AI recommendation"})
                    self._cmd.poll()
            elif action.action_type == "RESTART_NODE":
                if self._cmd:
                    self._cmd.inject({"type": "RESTART", "reason": "AI recommendation"})
                    self._cmd.poll()
            elif action.action_type in ("ALERT", "LOG_ONLY"):
                pass   # Logging is the action
            else:
                logger.warning("Unknown action_type '%s' — no-op", action.action_type)

            action.status = ActionStatus.EXECUTED
            self._log("action_executed", {
                "action_id": action.action_id,
                "action_type": action.action_type,
                "tier": action.tier,
                "reasoning": action.reasoning,
            })
        except Exception:
            logger.exception("Error executing action %s", action.action_id)

    # ---- Notification -----------------------------------------------------

    def _notify(self, action: PendingAction, require_approval: bool) -> None:
        if self._bot is None:
            return
        try:
            self._bot.send_action_notification(action, require_approval=require_approval)
        except Exception:
            logger.warning("Failed to send Telegram notification", exc_info=True)

    # ---- Timeout loop -----------------------------------------------------

    def _timeout_loop(self) -> None:
        while self._running:
            time.sleep(10)
            self._check_timeouts()

    def _check_timeouts(self) -> None:
        """Check and resolve expired pending actions. Exposed for testing."""
        with self._lock:
            expired = [
                a for a in self._pending.values()
                if a.status == ActionStatus.PENDING and a.is_expired()
            ]
        for action in expired:
            if action.auto_approve_on_timeout:
                logger.info("TIER_2 action %s auto-approved (timeout)", action.action_id)
                self._log("action_auto_approved", {"action_id": action.action_id})
                self._execute_approved(action)
            else:
                with self._lock:
                    action.status = ActionStatus.EXPIRED
                logger.info("TIER_3 action %s auto-rejected (timeout)", action.action_id)
                self._log("action_expired", {"action_id": action.action_id})
                if self._bot:
                    try:
                        self._bot.send_text(f"⏰ Action {action.action_id} expired — auto-rejected.")
                    except Exception:
                        pass

    # ---- Helpers ----------------------------------------------------------

    def _log(self, event_type: str, data: dict) -> None:
        if self._audit:
            try:
                self._audit.log(event_type, data)
            except Exception:
                pass
