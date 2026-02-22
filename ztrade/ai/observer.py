"""AIObserver — subscribes to the event bus and detects trading anomalies.

Anomaly detection rules:
  - High signal rejection rate > 80% over last 20 decisions
  - R1 daily-loss circuit breaker triggered ≥ 2 times within 60 min
  - RiskEngine entered HALTED state
  - Alert event with level ERROR or CRITICAL received
"""

from __future__ import annotations

import logging
import time
from collections import deque
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

# Thresholds
REJECTION_WINDOW       = 20     # sliding window size
REJECTION_RATE_THRESHOLD = 0.80 # 80 % rejection triggers analysis
R1_WINDOW_S            = 3600   # 60-minute window for R1 repeat detection
R1_REPEAT_THRESHOLD    = 2      # R1 triggers ≥ 2 times → escalate


class AnomalyEvent:
    """Structured anomaly detected by the observer."""

    def __init__(self, anomaly_type: str, data: dict, severity: int) -> None:
        self.anomaly_type = anomaly_type   # e.g. "high_rejection_rate"
        self.data = data
        self.severity = severity           # 1 = low / 2 = medium / 3 = high
        self.ts = int(time.time() * 1000)


class AIObserver:
    """Monitors event bus and fires anomaly callbacks."""

    def __init__(
        self,
        bus: Any,
        clock: Any,
        on_anomaly: Callable[[AnomalyEvent], None],
    ) -> None:
        self._clock = clock
        self._on_anomaly = on_anomaly

        # Rolling window of recent risk decisions
        self._recent_decisions: deque = deque(maxlen=REJECTION_WINDOW)

        # Timestamps of R1 triggers within the last hour
        self._r1_triggers: deque = deque()   # deque of epoch_ms floats

        # Deduplicate: avoid firing same anomaly type repeatedly within cooldown
        self._last_anomaly_ts: dict[str, float] = {}
        self._cooldown_s = 300   # 5-minute cooldown per anomaly type

        # Subscribe to event topics
        bus.subscribe("events.risk_decision.*", self._on_risk_decision)
        bus.subscribe("events.system.alert",    self._on_alert)
        bus.subscribe("events.system",          self._on_system)

    # ---- Event handlers ---------------------------------------------------

    def _on_risk_decision(self, event: Any) -> None:
        from ztrade.core.events.risk import RiskDecision

        decision = event.decision
        self._recent_decisions.append(decision)

        # Check rejection rate
        if len(self._recent_decisions) >= 10:
            rate = self._rejection_rate()
            if rate > REJECTION_RATE_THRESHOLD:
                self._fire("high_rejection_rate", {
                    "rate": round(rate, 3),
                    "window": len(self._recent_decisions),
                    "recent_rules": [getattr(e, "triggered_rules", []) for e in []],
                }, severity=1)

        # Track R1 circuit-breaker activations
        if hasattr(event, "triggered_rules") and "R1" in event.triggered_rules:
            now_ms = self._clock.timestamp_ms()
            self._r1_triggers.append(now_ms)
            self._prune_r1_window(now_ms)
            if len(self._r1_triggers) >= R1_REPEAT_THRESHOLD:
                self._fire("r1_repeated", {
                    "count": len(self._r1_triggers),
                    "window_s": R1_WINDOW_S,
                }, severity=3)

    def _on_alert(self, event: Any) -> None:
        from ztrade.core.events.system import AlertLevel

        level = getattr(event, "level", None)
        if level in (AlertLevel.ERROR, AlertLevel.CRITICAL):
            self._fire("system_alert", {
                "level": level.value if hasattr(level, "value") else str(level),
                "message": getattr(event, "message", ""),
                "exchange": getattr(event, "exchange", ""),
            }, severity=2)

    def _on_system(self, event: Any) -> None:
        from ztrade.core.events.system import SystemHaltedEvent

        if isinstance(event, SystemHaltedEvent):
            self._fire("system_halted", {
                "exchange": event.exchange,
                "reason": event.reason,
            }, severity=3)

    # ---- Helpers ----------------------------------------------------------

    def _rejection_rate(self) -> float:
        from ztrade.core.events.risk import RiskDecision

        if not self._recent_decisions:
            return 0.0
        denied = sum(1 for d in self._recent_decisions if d == RiskDecision.DENIED)
        return denied / len(self._recent_decisions)

    def _prune_r1_window(self, now_ms: int) -> None:
        cutoff = now_ms - R1_WINDOW_S * 1000
        while self._r1_triggers and self._r1_triggers[0] < cutoff:
            self._r1_triggers.popleft()

    def _fire(self, anomaly_type: str, data: dict, severity: int) -> None:
        now = time.monotonic()
        last = self._last_anomaly_ts.get(anomaly_type, 0.0)
        if now - last < self._cooldown_s:
            return   # within cooldown — suppress duplicate
        self._last_anomaly_ts[anomaly_type] = now
        anomaly = AnomalyEvent(anomaly_type=anomaly_type, data=data, severity=severity)
        logger.info("AI anomaly detected: %s (severity=%d)", anomaly_type, severity)
        try:
            self._on_anomaly(anomaly)
        except Exception:
            logger.exception("Error in anomaly handler")
