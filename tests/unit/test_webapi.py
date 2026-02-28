"""Unit tests for Phase 8: WebAPI routes."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ztrade.webapi import deps
from ztrade.webapi.app import app

# ── Fixtures ──────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def clear_registry():
    """Reset global node registry between tests."""
    deps._node_registry.clear()
    deps._redis_client = None
    yield
    deps._node_registry.clear()
    deps._redis_client = None


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture()
def running_node():
    """Return a minimal fake TradingNode registered in deps."""
    from unittest.mock import MagicMock
    from ztrade.trading_node.node import NodeState

    node = MagicMock()
    node.state = NodeState.RUNNING
    node._mode = "paper"
    node._connection_manager = None
    node._portfolio = None
    node._cache = None
    node._command_handler = MagicMock()

    deps.register_node("test", node)
    return node


# ── Health ────────────────────────────────────────────────────────────────


class TestHealth:
    def test_health_ok(self, client):
        res = client.get("/health")
        assert res.status_code == 200
        assert res.json()["status"] == "ok"

    def test_root_redirects_to_admin(self, client):
        res = client.get("/", follow_redirects=False)
        assert res.status_code in (301, 302, 307, 308)
        assert "/admin" in res.headers["location"]


# ── Nodes ─────────────────────────────────────────────────────────────────


class TestNodes:
    def test_list_nodes_empty(self, client):
        res = client.get("/api/v1/nodes")
        assert res.status_code == 200
        assert res.json()["data"] == []

    def test_list_nodes_with_one(self, client, running_node):
        res = client.get("/api/v1/nodes")
        assert res.status_code == 200
        data = res.json()["data"]
        assert len(data) == 1
        assert data[0]["exchange"] == "test"
        assert data[0]["state"] == "RUNNING"
        assert data[0]["mode"] == "paper"

    def test_get_node_found(self, client, running_node):
        res = client.get("/api/v1/nodes/test")
        assert res.status_code == 200
        assert res.json()["data"]["exchange"] == "test"

    def test_get_node_not_found(self, client):
        res = client.get("/api/v1/nodes/binance")
        assert res.status_code == 404

    def test_send_command_pause(self, client, running_node):
        res = client.post("/api/v1/nodes/test/command", json={"type": "PAUSE"})
        assert res.status_code == 200
        data = res.json()["data"]
        assert data["accepted"] is True
        # command_handler.inject should have been called
        running_node._command_handler.inject.assert_called_once()

    def test_send_command_resume(self, client, running_node):
        res = client.post("/api/v1/nodes/test/command", json={"type": "RESUME"})
        assert res.status_code == 200

    def test_send_unknown_command_rejected(self, client, running_node):
        res = client.post("/api/v1/nodes/test/command", json={"type": "NUKE"})
        assert res.status_code == 400

    def test_send_command_no_node_no_redis(self, client):
        # No node, no redis → 503
        res = client.post("/api/v1/nodes/binance/command", json={"type": "PING"})
        assert res.status_code == 503

    def test_send_command_no_node_uses_redis(self, client):
        """When no in-process node but Redis available, command is queued."""
        from unittest.mock import MagicMock
        mock_redis = MagicMock()
        mock_redis.rpush = MagicMock(return_value=1)
        deps._redis_client = mock_redis

        res = client.post("/api/v1/nodes/binance/command", json={"type": "PING"})
        assert res.status_code == 200
        assert res.json()["data"]["accepted"] is True
        mock_redis.rpush.assert_called_once()


# ── Positions ─────────────────────────────────────────────────────────────


class TestPositions:
    def test_list_positions_empty(self, client):
        res = client.get("/api/v1/positions")
        assert res.status_code == 200
        assert res.json()["data"] == []

    def test_list_positions_no_portfolio(self, client, running_node):
        # node._portfolio is None → empty list
        res = client.get("/api/v1/positions")
        assert res.status_code == 200
        assert res.json()["data"] == []

    def test_list_positions_with_data(self, client):
        from unittest.mock import MagicMock
        from decimal import Decimal
        from ztrade.trading_node.node import NodeState

        # Build a fake position
        pos = MagicMock()
        pos.side = "LONG"
        pos.quantity = Decimal("0.1")
        pos.avg_entry_price = Decimal("42000")

        portfolio = MagicMock()
        portfolio.get_all_positions.return_value = {"strat1:BTCUSDT": pos}

        node = MagicMock()
        node.state = NodeState.RUNNING
        node._mode = "paper"
        node._connection_manager = None
        node._portfolio = portfolio
        node._cache = None
        deps.register_node("test", node)

        res = client.get("/api/v1/positions")
        assert res.status_code == 200
        data = res.json()["data"]
        assert len(data) == 1
        assert data[0]["instrument_id"] == "BTCUSDT"
        assert data[0]["strategy_id"] == "strat1"
        assert data[0]["side"] == "LONG"

    def test_list_positions_for_exchange(self, client, running_node):
        res = client.get("/api/v1/positions/test")
        assert res.status_code == 200
        assert isinstance(res.json()["data"], list)

    def test_list_positions_unknown_exchange(self, client):
        res = client.get("/api/v1/positions/unknown")
        assert res.status_code == 404


# ── Orders ────────────────────────────────────────────────────────────────


class TestOrders:
    def test_list_orders_empty(self, client):
        res = client.get("/api/v1/orders")
        assert res.status_code == 200
        assert res.json()["data"] == []

    def test_list_orders_no_cache(self, client, running_node):
        # node._cache is None
        res = client.get("/api/v1/orders")
        assert res.status_code == 200
        assert res.json()["data"] == []

    def test_list_orders_with_exchange_filter(self, client, running_node):
        res = client.get("/api/v1/orders?exchange=test")
        assert res.status_code == 200

    def test_list_orders_limit(self, client, running_node):
        res = client.get("/api/v1/orders?limit=5")
        assert res.status_code == 200


# ── Risk ──────────────────────────────────────────────────────────────────


class TestRisk:
    def test_risk_node_not_in_process(self, client):
        res = client.get("/api/v1/risk/binance")
        assert res.status_code == 404

    def test_risk_with_node(self, client, running_node):
        from unittest.mock import MagicMock
        from ztrade.risk.risk_engine import EngineState

        risk_engine = MagicMock()
        risk_engine._state = EngineState.READY
        running_node._risk_engine = risk_engine
        running_node._cache = MagicMock()
        running_node._cache.get_account.return_value = {"balance": "10000", "daily_pnl": "-200", "used_margin": "2000"}

        res = client.get("/api/v1/risk/test")
        assert res.status_code == 200
        data = res.json()["data"]
        assert data["engine_state"] == "READY"
        assert "rules" in data
        assert len(data["rules"]) == 8
        # daily_pnl_pct = -200/10000*100 = -2%
        assert abs(data["daily_pnl_pct"] - (-2.0)) < 0.01

    def test_risk_rules_have_required_fields(self, client, running_node):
        from unittest.mock import MagicMock
        from ztrade.risk.risk_engine import EngineState

        running_node._risk_engine = MagicMock()
        running_node._risk_engine._state = EngineState.READY
        running_node._cache = MagicMock()
        running_node._cache.get_account.return_value = {}

        res = client.get("/api/v1/risk/test")
        assert res.status_code == 200
        for rule in res.json()["data"]["rules"]:
            assert "rule_id" in rule
            assert "name" in rule
            assert "status" in rule


# ── Webhook ───────────────────────────────────────────────────────────────


class TestWebhook:
    _SECRET = "test-webhook-secret"
    _PAYLOAD_DICT = {
        "strategy": "ma_cross",
        "exchange": "binance",
        "instrument_id": "BTCUSDT",
        "action": "LONG",
    }

    def _make_sig(self, body: bytes, secret: str) -> str:
        import hashlib, hmac
        return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    def test_webhook_no_secret_returns_403(self, client, monkeypatch):
        """Webhook is disabled when ZTRADE_WEBHOOK_SECRET is not set."""
        monkeypatch.delenv("ZTRADE_WEBHOOK_SECRET", raising=False)
        res = client.post("/api/v1/webhook/tradingview", json=self._PAYLOAD_DICT)
        assert res.status_code == 403

    def test_webhook_no_node_no_redis(self, client, monkeypatch):
        import json
        monkeypatch.setenv("ZTRADE_WEBHOOK_SECRET", self._SECRET)
        body = json.dumps(self._PAYLOAD_DICT).encode()
        sig = self._make_sig(body, self._SECRET)
        res = client.post(
            "/api/v1/webhook/tradingview",
            content=body,
            headers={"Content-Type": "application/json", "X-Webhook-Signature": sig},
        )
        assert res.status_code == 200
        data = res.json()
        assert data["received"] is True
        assert data["routed_to"] is None

    def test_webhook_queued_via_redis(self, client, monkeypatch):
        import json
        from unittest.mock import MagicMock
        monkeypatch.setenv("ZTRADE_WEBHOOK_SECRET", self._SECRET)
        mock_redis = MagicMock()
        mock_redis.rpush = MagicMock(return_value=1)
        deps._redis_client = mock_redis

        payload = {
            "strategy": "ma_cross",
            "exchange": "binance",
            "instrument_id": "ETHUSDT",
            "action": "SHORT",
            "stop_loss": "2900",
        }
        body = json.dumps(payload).encode()
        sig = self._make_sig(body, self._SECRET)
        res = client.post(
            "/api/v1/webhook/tradingview",
            content=body,
            headers={"Content-Type": "application/json", "X-Webhook-Signature": sig},
        )
        assert res.status_code == 200
        assert res.json()["received"] is True

    def test_webhook_invalid_payload(self, client):
        res = client.post("/api/v1/webhook/tradingview", json={"bad": "data"})
        assert res.status_code == 422   # Pydantic validation error


# ── Schemas ───────────────────────────────────────────────────────────────


class TestSchemas:
    def test_node_status_serializes(self):
        from ztrade.webapi.schemas import ConnectionSnapshot, NodeStatus
        ns = NodeStatus(
            exchange="binance",
            state="RUNNING",
            mode="paper",
            connections=ConnectionSnapshot(market_ws="connected", private_ws="connected", redis="connected"),
            heartbeat_ago_s=2.5,
        )
        d = ns.model_dump()
        assert d["exchange"] == "binance"
        assert d["heartbeat_ago_s"] == 2.5

    def test_backtest_request_defaults(self):
        from ztrade.webapi.schemas import BacktestRequest
        req = BacktestRequest(strategy="ma_cross", instrument_id="BTCUSDT", start="2024-01-01", end="2024-06-01")
        assert req.interval == "1m"
        assert req.balance == 10_000
        assert req.leverage == 10

    def test_webhook_signal_optional_fields(self):
        from ztrade.webapi.schemas import WebhookSignal
        ws = WebhookSignal(strategy="s", exchange="binance", instrument_id="BTCUSDT", action="LONG")
        assert ws.price is None
        assert ws.stop_loss is None


# ── Deps ──────────────────────────────────────────────────────────────────


class TestDeps:
    def test_register_unregister_node(self):
        from unittest.mock import MagicMock
        node = MagicMock()
        deps.register_node("okx", node)
        assert "okx" in deps._node_registry
        deps.unregister_node("okx")
        assert "okx" not in deps._node_registry

    def test_list_nodes_multiple(self):
        from unittest.mock import MagicMock
        from ztrade.trading_node.node import NodeState

        for exch in ["binance", "okx"]:
            n = MagicMock()
            n.state = NodeState.RUNNING
            n._mode = "paper"
            n._connection_manager = None
            deps.register_node(exch, n)

        nodes = deps.list_nodes()
        assert len(nodes) == 2
        exchanges = {n.exchange for n in nodes}
        assert "binance" in exchanges
        assert "okx" in exchanges

    def test_send_redis_command_no_redis(self):
        result = deps.send_redis_command("binance", {"type": "PING"})
        assert result is False

    def test_send_redis_command_with_redis(self):
        from unittest.mock import MagicMock
        mock_redis = MagicMock()
        mock_redis.rpush = MagicMock(return_value=1)
        deps._redis_client = mock_redis

        result = deps.send_redis_command("binance", {"type": "PING"})
        assert result is True
        mock_redis.rpush.assert_called_once()
