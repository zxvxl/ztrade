"""AIAnalyzer — calls Claude Haiku API to generate ActionRecommendation.

Rate-limited to at most one call per 60 seconds to avoid token abuse.
When no API key is configured, returns a deterministic rule-based recommendation.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Optional

logger = logging.getLogger(__name__)

# Rate limit
_MIN_CALL_INTERVAL_S = 60.0
_MODEL = "claude-haiku-4-5-20251001"


@dataclass
class ActionRecommendation:
    """Structured output from the analyzer."""
    tier: int                    # 1, 2, or 3
    action_type: str             # ALERT / PAUSE_STRATEGY / RESTART_NODE / etc.
    parameters: dict             # action-specific params
    reasoning: str               # human-readable explanation
    anomaly_type: str = ""       # original anomaly that triggered this


class AIAnalyzer:
    """Wraps Claude API for structured trading analysis."""

    def __init__(self, api_key: Optional[str] = None) -> None:
        self._api_key = api_key
        self._client = None
        self._last_call_ts: float = 0.0

        if api_key:
            try:
                import anthropic
                self._client = anthropic.Anthropic(api_key=api_key)
                logger.info("AIAnalyzer: Claude client initialised")
            except ImportError:
                logger.warning("anthropic package not installed — using rule-based fallback")

    # ---- Public API -------------------------------------------------------

    def analyze(
        self,
        anomaly_type: str,
        anomaly_data: dict,
        context: dict,
    ) -> ActionRecommendation:
        """Return an ActionRecommendation for the given anomaly.

        Falls back to rule-based logic if:
        - No API key configured
        - Rate limit hit
        - API call fails
        """
        if self._client is None:
            return self._rule_based(anomaly_type, anomaly_data, context)

        now = time.monotonic()
        if now - self._last_call_ts < _MIN_CALL_INTERVAL_S:
            logger.debug("AIAnalyzer: rate limit hit — using rule-based fallback")
            return self._rule_based(anomaly_type, anomaly_data, context)

        try:
            rec = self._call_api(anomaly_type, anomaly_data, context)
            self._last_call_ts = time.monotonic()
            return rec
        except Exception:
            logger.exception("AIAnalyzer: API call failed — using rule-based fallback")
            return self._rule_based(anomaly_type, anomaly_data, context)

    # ---- Claude API call --------------------------------------------------

    def _call_api(
        self,
        anomaly_type: str,
        anomaly_data: dict,
        context: dict,
    ) -> ActionRecommendation:
        prompt = self._build_prompt(anomaly_type, anomaly_data, context)
        message = self._client.messages.create(
            model=_MODEL,
            max_tokens=512,
            messages=[{"role": "user", "content": prompt}],
        )
        text = message.content[0].text.strip()
        return self._parse_response(text, anomaly_type)

    def _build_prompt(self, anomaly_type: str, anomaly_data: dict, context: dict) -> str:
        return f"""You are the AI risk advisor for Z-Trade, an automated crypto trading system.

ANOMALY DETECTED: {anomaly_type}
ANOMALY DATA: {json.dumps(anomaly_data, default=str)}

CURRENT SYSTEM CONTEXT:
{json.dumps(context, default=str, indent=2)}

Based on this information, provide a single structured action recommendation.
Respond ONLY with a valid JSON object (no markdown, no explanation outside JSON):

{{
  "tier": <1, 2, or 3>,
  "action_type": "<ALERT|PAUSE_STRATEGY|RESTART_NODE|REDUCE_LEVERAGE|LOG_ONLY>",
  "parameters": {{}},
  "reasoning": "<1-2 sentences explaining the recommendation>"
}}

Tier guide:
- 1 (AUTO): Safe informational actions — logging, alerts. No approval needed.
- 2 (NOTIFY): Moderate intervention — pause strategy. Auto-approved after 5 min if no human response.
- 3 (REQUIRE): Significant action — restart node, change risk limits. Requires explicit human approval.

Current risk state: {context.get('risk_engine_state', 'UNKNOWN')}
Rule: If risk_engine_state is HALTED, tier must be 1 (ALERT only — system already managing the crisis).
"""

    def _parse_response(self, text: str, anomaly_type: str) -> ActionRecommendation:
        # Strip markdown code fences if present
        text = text.strip()
        if text.startswith("```"):
            lines = text.splitlines()
            text = "\n".join(lines[1:-1]) if len(lines) > 2 else text
        data = json.loads(text)
        return ActionRecommendation(
            tier=int(data.get("tier", 1)),
            action_type=str(data.get("action_type", "ALERT")),
            parameters=data.get("parameters", {}),
            reasoning=str(data.get("reasoning", "")),
            anomaly_type=anomaly_type,
        )

    # ---- Rule-based fallback ----------------------------------------------

    def _rule_based(
        self, anomaly_type: str, anomaly_data: dict, context: dict
    ) -> ActionRecommendation:
        """Deterministic fallback rules — no external dependency."""
        halted = context.get("risk_engine_state") == "HALTED"

        if halted:
            return ActionRecommendation(
                tier=1, action_type="ALERT",
                parameters={"anomaly": anomaly_type},
                reasoning="Risk engine is HALTED — alert only, no further action.",
                anomaly_type=anomaly_type,
            )

        rules = {
            "high_rejection_rate": ActionRecommendation(
                tier=1, action_type="ALERT",
                parameters={"rate": anomaly_data.get("rate")},
                reasoning=f"Signal rejection rate {anomaly_data.get('rate', 0)*100:.0f}% exceeds threshold. Logging for review.",
                anomaly_type=anomaly_type,
            ),
            "r1_repeated": ActionRecommendation(
                tier=2, action_type="PAUSE_STRATEGY",
                parameters={"reason": "R1 circuit breaker triggered repeatedly"},
                reasoning="Daily loss limit triggered multiple times. Recommend pausing strategy until manual review.",
                anomaly_type=anomaly_type,
            ),
            "system_alert": ActionRecommendation(
                tier=2, action_type="ALERT",
                parameters=anomaly_data,
                reasoning="Critical system alert received. Operator notification sent.",
                anomaly_type=anomaly_type,
            ),
            "system_halted": ActionRecommendation(
                tier=3, action_type="RESTART_NODE",
                parameters={"exchange": anomaly_data.get("exchange")},
                reasoning="Trading node halted. Requesting operator approval to restart.",
                anomaly_type=anomaly_type,
            ),
        }
        return rules.get(anomaly_type, ActionRecommendation(
            tier=1, action_type="LOG_ONLY",
            parameters=anomaly_data,
            reasoning=f"Unknown anomaly type '{anomaly_type}'. Logged for review.",
            anomaly_type=anomaly_type,
        ))
