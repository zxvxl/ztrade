"""AIAutonomyEngine — orchestrates all AI components.

Wired into TradingNode as self._ai_autonomy during _stage4_init_engines().
Gracefully degrades when Telegram token / Anthropic API key are not configured.

Config keys (from node config dict):
  ai.anthropic_api_key   — Anthropic API key
  ai.telegram_token      — Telegram bot token
  ai.telegram_chat_id    — Telegram chat ID to send messages to
  ai.audit_log           — path to JSONL audit log (default: logs/ai_audit.jsonl)
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from ztrade.ai.actuator import AIActuator
from ztrade.ai.analyzer import AIAnalyzer
from ztrade.ai.audit_log import AuditLogger
from ztrade.ai.observer import AIObserver, AnomalyEvent

logger = logging.getLogger(__name__)


class AIAutonomyEngine:
    """Top-level AI autonomy layer orchestrator."""

    def __init__(
        self,
        clock: Any,
        bus: Any,
        cache: Any,
        risk_engine: Any,
        signal_engine: Any,
        command_handler: Any,
        config: Optional[dict] = None,
    ) -> None:
        cfg = config or {}
        ai_cfg = cfg.get("ai", {})

        self._clock = clock
        self._bus = bus
        self._cache = cache
        self._risk_engine = risk_engine
        self._signal_engine = signal_engine
        self._command_handler = command_handler

        # Audit log (always active)
        audit_path = ai_cfg.get("audit_log", "logs/ai_audit.jsonl")
        self._audit = AuditLogger(path=audit_path)

        # Telegram bot (optional)
        self._bot = self._init_telegram(ai_cfg)

        # Actuator (wires Telegram + audit)
        self._actuator = AIActuator(
            command_handler=command_handler,
            telegram_bot=self._bot,
            audit_log=self._audit,
        )

        # Analyzer (Claude API optional)
        self._analyzer = AIAnalyzer(
            api_key=ai_cfg.get("anthropic_api_key"),
        )

        # Observer (subscribes to bus immediately)
        self._observer = AIObserver(
            bus=bus,
            clock=clock,
            on_anomaly=self._on_anomaly,
        )

        logger.info(
            "AIAutonomyEngine initialised (telegram=%s, llm=%s)",
            self._bot is not None,
            self._analyzer._client is not None,
        )

    # ---- Anomaly callback -------------------------------------------------

    def _on_anomaly(self, anomaly: AnomalyEvent) -> None:
        """Triggered by AIObserver when an anomaly is detected."""
        logger.info(
            "Anomaly received: %s (severity=%d)", anomaly.anomaly_type, anomaly.severity
        )
        self._audit.log("anomaly_detected", {
            "anomaly_type": anomaly.anomaly_type,
            "severity": anomaly.severity,
            "data": anomaly.data,
        })

        # Build context for analyzer
        context = self._build_context()

        # Call analyzer (may use Claude API or rule-based fallback)
        try:
            recommendation = self._analyzer.analyze(
                anomaly_type=anomaly.anomaly_type,
                anomaly_data=anomaly.data,
                context=context,
            )
        except Exception:
            logger.exception("Analyzer failed — skipping action")
            return

        # Dispatch through actuator
        action_id = self._actuator.dispatch(recommendation)
        logger.info(
            "AI action dispatched: id=%s tier=%d type=%s",
            action_id, recommendation.tier, recommendation.action_type,
        )

    # ---- Context builder --------------------------------------------------

    def _build_context(self) -> dict:
        ctx: dict = {}

        # Risk engine state
        if self._risk_engine:
            state = getattr(self._risk_engine, "_state", None)
            ctx["risk_engine_state"] = state.value if hasattr(state, "value") else str(state)
        else:
            ctx["risk_engine_state"] = "UNKNOWN"

        # Account state from cache
        if self._cache:
            account = self._cache.get_account() or {}
            ctx["account"] = {k: str(v) for k, v in account.items()}

        return ctx

    # ---- Telegram init ----------------------------------------------------

    def _init_telegram(self, cfg: dict) -> Optional[Any]:
        token = cfg.get("telegram_token")
        chat_id = str(cfg.get("telegram_chat_id", ""))
        if not token or not chat_id:
            logger.info("AIAutonomyEngine: Telegram not configured — notifications disabled")
            return None

        from ztrade.ai.telegram_bot import TelegramBot

        bot = TelegramBot(
            token=token,
            chat_id=chat_id,
            on_approve=self._actuator.approve,
            on_reject=lambda action_id: self._actuator.reject(action_id, "telegram"),
            status_provider=self._status_text,
        )
        bot.start()
        return bot

    def _status_text(self) -> str:
        ctx = self._build_context()
        lines = [f"Risk engine: {ctx.get('risk_engine_state', 'N/A')}"]
        pending = self._actuator.pending_actions()
        if pending:
            lines.append(f"Pending AI actions: {len(pending)}")
        return "\n".join(lines)

    # ---- Public API -------------------------------------------------------

    def pending_actions(self) -> list:
        return self._actuator.pending_actions()

    def all_decisions(self) -> list:
        return self._actuator.all_actions()

    def stop(self) -> None:
        self._actuator.stop()
        if self._bot:
            self._bot.stop()
        self._audit.close()
        logger.info("AIAutonomyEngine stopped")
