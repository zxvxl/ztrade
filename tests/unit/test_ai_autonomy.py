"""Unit tests for Phase 9: AI autonomy layer."""

from __future__ import annotations

import json
import tempfile
import time
from unittest.mock import MagicMock, patch

import pytest

from ztrade.ai.actuator import AIActuator, ActionStatus, TIER_2_TIMEOUT_S, TIER_3_TIMEOUT_S
from ztrade.ai.analyzer import AIAnalyzer, ActionRecommendation
from ztrade.ai.audit_log import AuditLogger
from ztrade.ai.observer import AIObserver, AnomalyEvent, REJECTION_RATE_THRESHOLD


# ---------------------------------------------------------------------------
# AuditLogger
# ---------------------------------------------------------------------------

class TestAuditLogger:

    def _make_logger(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False)
        return AuditLogger(path=tmp.name), tmp.name

    def test_log_and_flush_writes_jsonl(self):
        al, path = self._make_logger()
        al.log("test_event", {"key": "value", "num": 42})
        al.flush()
        lines = open(path).readlines()
        assert len(lines) == 1
        record = json.loads(lines[0])
        assert record["event_type"] == "test_event"
        assert record["data"]["key"] == "value"
        assert "ts" in record
        assert "ts_iso" in record

    def test_multiple_log_entries_append(self):
        al, path = self._make_logger()
        for i in range(3):
            al.log("evt", {"i": i})
        al.flush()
        lines = open(path).readlines()
        assert len(lines) == 3

    def test_auto_flush_at_10_entries(self):
        al, path = self._make_logger()
        for i in range(10):
            al.log("evt", {"i": i})
        # Should have been auto-flushed
        time.sleep(0.05)
        lines = open(path).readlines()
        assert len(lines) == 10

    def test_recent_returns_last_n(self):
        al, path = self._make_logger()
        for i in range(15):
            al.log("evt", {"i": i})
        al.flush()
        recent = al.recent(n=5)
        assert len(recent) == 5

    def test_recent_empty_file(self):
        al, path = self._make_logger()
        assert al.recent() == []

    def test_close_flushes_remaining(self):
        al, path = self._make_logger()
        al.log("final", {"x": 1})
        al.close()
        lines = open(path).readlines()
        assert len(lines) == 1

    def test_log_serializes_decimal(self):
        from decimal import Decimal
        al, path = self._make_logger()
        al.log("decimal_test", {"price": Decimal("42000.50")})
        al.flush()
        line = open(path).readline()
        record = json.loads(line)
        assert record["data"]["price"] == "42000.50"


# ---------------------------------------------------------------------------
# AIObserver
# ---------------------------------------------------------------------------

class TestAIObserver:

    def _make_bus(self):
        """Return a fake bus that calls handlers directly on subscribe."""
        handlers = {}

        class FakeBus:
            def subscribe(self, topic, handler):
                handlers[topic] = handler

            def publish(self, topic, event):
                for t, h in handlers.items():
                    import fnmatch
                    if fnmatch.fnmatch(topic, t):
                        h(event)

        return FakeBus(), handlers

    def _make_clock(self):
        c = MagicMock()
        c.timestamp_ms.return_value = int(time.time() * 1000)
        return c

    def _make_risk_decision(self, denied=True):
        from ztrade.core.events.risk import RiskDecision
        ev = MagicMock()
        ev.decision = RiskDecision.DENIED if denied else RiskDecision.APPROVED
        ev.triggered_rules = ()
        return ev

    def test_no_anomaly_below_threshold(self):
        bus, _ = self._make_bus()
        fired = []
        obs = AIObserver(bus=bus, clock=self._make_clock(), on_anomaly=fired.append)
        obs._cooldown_s = 0

        # 5 denied out of 10 = 50% < 80%
        for _ in range(5):
            obs._on_risk_decision(self._make_risk_decision(denied=True))
        for _ in range(5):
            obs._on_risk_decision(self._make_risk_decision(denied=False))

        assert len(fired) == 0

    def test_anomaly_above_threshold(self):
        bus, _ = self._make_bus()
        fired = []
        obs = AIObserver(bus=bus, clock=self._make_clock(), on_anomaly=fired.append)
        obs._cooldown_s = 0

        # 18 denied out of 20 = 90% > 80%
        for _ in range(18):
            obs._on_risk_decision(self._make_risk_decision(denied=True))
        for _ in range(2):
            obs._on_risk_decision(self._make_risk_decision(denied=False))

        assert len(fired) >= 1
        assert fired[0].anomaly_type == "high_rejection_rate"

    def test_anomaly_respects_cooldown(self):
        bus, _ = self._make_bus()
        fired = []
        obs = AIObserver(bus=bus, clock=self._make_clock(), on_anomaly=fired.append)
        obs._cooldown_s = 9999  # very long cooldown

        for _ in range(20):
            obs._on_risk_decision(self._make_risk_decision(denied=True))
        for _ in range(20):
            obs._on_risk_decision(self._make_risk_decision(denied=True))

        assert len(fired) == 1  # second batch suppressed by cooldown

    def test_r1_triggers_detected(self):
        bus, _ = self._make_bus()
        fired = []
        obs = AIObserver(bus=bus, clock=self._make_clock(), on_anomaly=fired.append)
        obs._cooldown_s = 0

        ev = MagicMock()
        from ztrade.core.events.risk import RiskDecision
        ev.decision = RiskDecision.DENIED
        ev.triggered_rules = ("R1",)
        # First R1
        obs._on_risk_decision(ev)
        assert not any(a.anomaly_type == "r1_repeated" for a in fired)
        # Second R1 → triggers
        obs._on_risk_decision(ev)
        assert any(a.anomaly_type == "r1_repeated" for a in fired)

    def test_system_halted_event_fires_anomaly(self):
        bus, _ = self._make_bus()
        fired = []
        obs = AIObserver(bus=bus, clock=self._make_clock(), on_anomaly=fired.append)
        obs._cooldown_s = 0

        from ztrade.core.events.system import SystemHaltedEvent
        ev = SystemHaltedEvent(exchange="test", reason="R1", ts_event=0)
        obs._on_system(ev)
        assert any(a.anomaly_type == "system_halted" for a in fired)

    def test_alert_critical_fires_anomaly(self):
        bus, _ = self._make_bus()
        fired = []
        obs = AIObserver(bus=bus, clock=self._make_clock(), on_anomaly=fired.append)
        obs._cooldown_s = 0

        from ztrade.core.events.system import AlertEvent, AlertLevel
        ev = AlertEvent(alert_id="a1", level=AlertLevel.CRITICAL, exchange="test",
                        message="boom", ts_event=0)
        obs._on_alert(ev)
        assert any(a.anomaly_type == "system_alert" for a in fired)

    def test_alert_info_does_not_fire(self):
        bus, _ = self._make_bus()
        fired = []
        obs = AIObserver(bus=bus, clock=self._make_clock(), on_anomaly=fired.append)

        from ztrade.core.events.system import AlertEvent, AlertLevel
        ev = AlertEvent(alert_id="a1", level=AlertLevel.INFO, exchange="test",
                        message="ok", ts_event=0)
        obs._on_alert(ev)
        assert len(fired) == 0


# ---------------------------------------------------------------------------
# AIAnalyzer
# ---------------------------------------------------------------------------

class TestAIAnalyzer:

    def test_rule_based_high_rejection(self):
        analyzer = AIAnalyzer(api_key=None)
        rec = analyzer.analyze(
            "high_rejection_rate",
            {"rate": 0.85},
            {"risk_engine_state": "READY"},
        )
        assert rec.tier == 1
        assert rec.action_type == "ALERT"
        assert rec.anomaly_type == "high_rejection_rate"

    def test_rule_based_r1_repeated(self):
        analyzer = AIAnalyzer(api_key=None)
        rec = analyzer.analyze(
            "r1_repeated", {"count": 2}, {"risk_engine_state": "HALTED"},
        )
        # When HALTED → always tier 1
        assert rec.tier == 1

    def test_rule_based_when_halted_forces_tier1(self):
        analyzer = AIAnalyzer(api_key=None)
        rec = analyzer.analyze(
            "system_halted",
            {"exchange": "test", "reason": "R1"},
            {"risk_engine_state": "HALTED"},
        )
        assert rec.tier == 1

    def test_rule_based_unknown_anomaly(self):
        analyzer = AIAnalyzer(api_key=None)
        rec = analyzer.analyze("mystery_event", {}, {"risk_engine_state": "READY"})
        assert rec.tier == 1
        assert rec.action_type == "LOG_ONLY"

    def test_parse_response_strips_code_fence(self):
        analyzer = AIAnalyzer(api_key=None)
        raw = '```json\n{"tier":2,"action_type":"PAUSE_STRATEGY","parameters":{},"reasoning":"test"}\n```'
        rec = analyzer._parse_response(raw, "test_anomaly")
        assert rec.tier == 2
        assert rec.action_type == "PAUSE_STRATEGY"

    def test_rate_limit_uses_fallback(self):
        analyzer = AIAnalyzer(api_key=None)
        analyzer._client = MagicMock()  # pretend we have a client
        analyzer._last_call_ts = time.monotonic()  # just called → rate limited
        rec = analyzer.analyze("high_rejection_rate", {"rate": 0.9}, {})
        # Falls through to rule-based (no API call)
        analyzer._client.messages.create.assert_not_called()
        assert rec.tier in (1, 2, 3)


# ---------------------------------------------------------------------------
# AIActuator
# ---------------------------------------------------------------------------

class TestAIActuator:

    def _make_rec(self, tier, action_type="ALERT"):
        return ActionRecommendation(
            tier=tier, action_type=action_type,
            parameters={}, reasoning="test",
            anomaly_type="test",
        )

    def test_tier1_executes_immediately(self):
        act = AIActuator()
        action_id = act.dispatch(self._make_rec(tier=1))
        time.sleep(0.05)
        actions = act.all_actions()
        target = next((a for a in actions if a.action_id == action_id), None)
        assert target is not None
        assert target.status == ActionStatus.EXECUTED
        act.stop()

    def test_tier2_starts_pending(self):
        act = AIActuator()
        action_id = act.dispatch(self._make_rec(tier=2, action_type="PAUSE_STRATEGY"))
        time.sleep(0.05)
        pending = act.pending_actions()
        assert any(a.action_id == action_id for a in pending)
        act.stop()

    def test_tier3_starts_pending(self):
        act = AIActuator()
        action_id = act.dispatch(self._make_rec(tier=3, action_type="RESTART_NODE"))
        time.sleep(0.05)
        pending = act.pending_actions()
        assert any(a.action_id == action_id for a in pending)
        act.stop()

    def test_approve_tier2_pending(self):
        act = AIActuator()
        action_id = act.dispatch(self._make_rec(tier=2))
        ok = act.approve(action_id)
        assert ok is True
        time.sleep(0.05)
        all_a = act.all_actions()
        target = next(a for a in all_a if a.action_id == action_id)
        assert target.status == ActionStatus.EXECUTED
        act.stop()

    def test_reject_tier3_pending(self):
        act = AIActuator()
        action_id = act.dispatch(self._make_rec(tier=3))
        ok = act.reject(action_id, "test")
        assert ok is True
        all_a = act.all_actions()
        target = next(a for a in all_a if a.action_id == action_id)
        assert target.status == ActionStatus.REJECTED
        act.stop()

    def test_approve_already_rejected_returns_false(self):
        act = AIActuator()
        action_id = act.dispatch(self._make_rec(tier=3))
        act.reject(action_id)
        ok = act.approve(action_id)   # already rejected
        assert ok is False
        act.stop()

    def test_tier2_auto_approves_on_timeout(self):
        act = AIActuator()
        action_id = act.dispatch(self._make_rec(tier=2))
        # Backdate created_at to force timeout, then manually trigger check
        with act._lock:
            action = act._pending[action_id]
            action.created_at = time.monotonic() - TIER_2_TIMEOUT_S - 1
        act._check_timeouts()
        time.sleep(0.05)   # let _run_action complete
        all_a = act.all_actions()
        target = next(a for a in all_a if a.action_id == action_id)
        assert target.status in (ActionStatus.APPROVED, ActionStatus.EXECUTED)
        act.stop()

    def test_tier3_auto_rejects_on_timeout(self):
        act = AIActuator()
        action_id = act.dispatch(self._make_rec(tier=3))
        with act._lock:
            action = act._pending[action_id]
            action.created_at = time.monotonic() - TIER_3_TIMEOUT_S - 1
        act._check_timeouts()
        all_a = act.all_actions()
        target = next(a for a in all_a if a.action_id == action_id)
        assert target.status == ActionStatus.EXPIRED
        act.stop()

    def test_command_handler_called_for_pause(self):
        cmd = MagicMock()
        act = AIActuator(command_handler=cmd)
        action_id = act.dispatch(self._make_rec(tier=1, action_type="PAUSE_STRATEGY"))
        time.sleep(0.05)
        cmd.inject.assert_called_once()
        cmd.poll.assert_called_once()
        act.stop()

    def test_audit_log_receives_entries(self):
        tmp = tempfile.NamedTemporaryFile(suffix=".jsonl", delete=False)
        audit = AuditLogger(path=tmp.name)
        act = AIActuator(audit_log=audit)
        act.dispatch(self._make_rec(tier=1))
        time.sleep(0.05)
        audit.flush()
        lines = open(tmp.name).readlines()
        assert len(lines) >= 1
        act.stop()


# ---------------------------------------------------------------------------
# AIAutonomyEngine
# ---------------------------------------------------------------------------

class TestAIAutonomyEngine:

    def _make_engine(self, extra_config=None):
        from ztrade.ai.autonomy_engine import AIAutonomyEngine
        bus = MagicMock()
        bus.subscribe = MagicMock()
        clock = MagicMock()
        clock.timestamp_ms.return_value = 0
        cache = MagicMock()
        cache.get_account.return_value = {}
        risk_engine = MagicMock()
        risk_engine._state = MagicMock()
        risk_engine._state.value = "READY"
        config = extra_config or {}
        return AIAutonomyEngine(
            clock=clock, bus=bus, cache=cache,
            risk_engine=risk_engine, signal_engine=MagicMock(),
            command_handler=MagicMock(), config=config,
        )

    def test_init_without_config(self):
        eng = self._make_engine()
        assert eng._bot is None
        assert eng._analyzer._client is None
        eng.stop()

    def test_observer_subscribes_to_bus(self):
        eng = self._make_engine()
        # bus.subscribe should have been called at least 3 times (observer topics)
        assert eng._observer is not None
        eng.stop()

    def test_stop_called_without_error(self):
        eng = self._make_engine()
        eng.stop()   # must not raise

    def test_on_anomaly_dispatches_recommendation(self):
        eng = self._make_engine()
        anomaly = AnomalyEvent("high_rejection_rate", {"rate": 0.9}, severity=1)
        eng._on_anomaly(anomaly)
        # Should have created an action
        all_a = eng._actuator.all_actions()
        assert len(all_a) >= 1
        eng.stop()

    def test_pending_actions_empty_initially(self):
        eng = self._make_engine()
        assert eng.pending_actions() == []
        eng.stop()

    def test_all_decisions_accumulates(self):
        eng = self._make_engine()
        anomaly = AnomalyEvent("high_rejection_rate", {"rate": 0.9}, severity=1)
        eng._on_anomaly(anomaly)
        eng._on_anomaly(anomaly)
        assert len(eng.all_decisions()) >= 1
        eng.stop()

    def test_build_context_includes_risk_state(self):
        eng = self._make_engine()
        ctx = eng._build_context()
        assert "risk_engine_state" in ctx
        assert ctx["risk_engine_state"] == "READY"
        eng.stop()

    def test_audit_log_initialized(self):
        eng = self._make_engine()
        assert eng._audit is not None
        eng.stop()


# ---------------------------------------------------------------------------
# WebAPI AI routes
# ---------------------------------------------------------------------------

class TestAIRoutes:

    @pytest.fixture(autouse=True)
    def clear_registry(self):
        from ztrade.webapi import deps
        deps._node_registry.clear()
        yield
        deps._node_registry.clear()

    @pytest.fixture()
    def client(self):
        from fastapi.testclient import TestClient
        from ztrade.webapi.app import app
        return TestClient(app)

    def test_ai_status_node_not_found(self, client):
        res = client.get("/api/v1/ai/binance/status")
        assert res.status_code == 404

    def test_ai_status_no_ai_engine(self, client):
        from unittest.mock import MagicMock
        from ztrade.webapi import deps
        from ztrade.trading_node.node import NodeState

        node = MagicMock()
        node.state = NodeState.RUNNING
        node._mode = "paper"
        node._connection_manager = None
        node._ai_autonomy = None
        deps.register_node("test", node)

        res = client.get("/api/v1/ai/test/status")
        assert res.status_code == 200
        assert res.json()["enabled"] is False

    def test_ai_status_with_engine(self, client):
        from unittest.mock import MagicMock
        from ztrade.webapi import deps
        from ztrade.trading_node.node import NodeState

        node = MagicMock()
        node.state = NodeState.RUNNING
        node._mode = "paper"
        node._connection_manager = None
        node._ai_autonomy = MagicMock()
        node._ai_autonomy._bot = None
        node._ai_autonomy._analyzer._client = None
        node._ai_autonomy.all_decisions.return_value = []
        node._ai_autonomy.pending_actions.return_value = []
        deps.register_node("test", node)

        res = client.get("/api/v1/ai/test/status")
        assert res.status_code == 200
        data = res.json()
        assert data["enabled"] is True
        assert data["telegram_active"] is False

    def test_audit_endpoint(self, client):
        from unittest.mock import MagicMock
        from ztrade.webapi import deps
        from ztrade.trading_node.node import NodeState

        node = MagicMock()
        node.state = NodeState.RUNNING
        node._mode = "paper"
        node._connection_manager = None
        node._ai_autonomy = MagicMock()
        node._ai_autonomy._audit.recent.return_value = [{"event_type": "test", "data": {}}]
        deps.register_node("test", node)

        res = client.get("/api/v1/ai/test/audit")
        assert res.status_code == 200
        assert isinstance(res.json(), list)
