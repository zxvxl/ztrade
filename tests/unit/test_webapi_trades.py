"""Unit tests for the trades route — decision chain view."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from ztrade.webapi import deps
from ztrade.webapi.app import app


# ── Fixtures ──────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def clear_registry():
    deps._node_registry.clear()
    yield
    deps._node_registry.clear()


@pytest.fixture()
def client():
    return TestClient(app)


def _make_position(side="LONG", qty="0.01", entry="42000", realized=None, is_closed=False):
    from ztrade.core.entities.position import PositionSide
    pos = MagicMock()
    pos.side = PositionSide.LONG if side == "LONG" else PositionSide.SHORT
    pos.quantity = Decimal(qty)
    pos.avg_entry_price = Decimal(entry)
    pos.realized_pnl = Decimal(realized) if realized else None
    pos.commission = Decimal("0.5")
    pos.is_closed = is_closed
    pos.ts_opened = 1706000000000  # ms
    pos.ts_closed = 1706010000000 if is_closed else None
    pos.exit_price = Decimal("43000") if is_closed else None
    pos.position_id = "test-pos-1"
    pos.instrument_id = "BTCUSDT"
    pos.strategy_id = "ma_cross"
    return pos


def _make_node(portfolio=None, cache=None):
    from ztrade.trading_node.node import NodeState
    node = MagicMock()
    node.state = NodeState.RUNNING
    node._mode = "paper"
    node._connection_manager = None
    node._portfolio = portfolio
    node._cache = cache
    node._ai_autonomy = None
    return node


# ── Tests ─────────────────────────────────────────────────────────────────

class TestTradesRoute:
    def test_no_node_returns_404(self, client):
        res = client.get("/api/v1/trades/unknown")
        assert res.status_code == 404

    def test_no_portfolio_returns_empty(self, client):
        node = _make_node(portfolio=None)
        deps.register_node("test", node)
        res = client.get("/api/v1/trades/test")
        assert res.status_code == 200
        assert res.json() == []

    def test_empty_portfolio_returns_empty(self, client):
        portfolio = MagicMock()
        portfolio.get_all_positions.return_value = {}
        cache = MagicMock()
        cache.get_all_positions.return_value = {}
        node = _make_node(portfolio=portfolio, cache=cache)
        deps.register_node("test", node)
        res = client.get("/api/v1/trades/test")
        assert res.status_code == 200
        assert res.json() == []

    def test_open_position_in_result(self, client):
        pos = _make_position(side="LONG", qty="0.01", entry="42000", is_closed=False)
        portfolio = MagicMock()
        portfolio.get_all_positions.return_value = {"ma_cross:BTCUSDT": pos}
        cache = MagicMock()
        cache.get_all_positions.return_value = {}
        node = _make_node(portfolio=portfolio, cache=cache)
        deps.register_node("test", node)

        res = client.get("/api/v1/trades/test")
        assert res.status_code == 200
        data = res.json()
        assert len(data) == 1
        assert data[0]["instrument_id"] == "BTCUSDT"
        assert data[0]["strategy_id"] == "ma_cross"
        assert data[0]["side"] == "LONG"
        assert data[0]["is_open"] is True

    def test_record_contains_required_fields(self, client):
        pos = _make_position()
        portfolio = MagicMock()
        portfolio.get_all_positions.return_value = {"strat1:BTCUSDT": pos}
        cache = MagicMock()
        cache.get_all_positions.return_value = {}
        node = _make_node(portfolio=portfolio, cache=cache)
        deps.register_node("test", node)

        res = client.get("/api/v1/trades/test")
        assert res.status_code == 200
        rec = res.json()[0]
        for field in ("trade_id", "strategy_id", "instrument_id", "side",
                      "open_time", "entry_price", "quantity", "is_open",
                      "risk_checked", "risk_decision"):
            assert field in rec, f"Missing field: {field}"

    def test_limit_parameter_respected(self, client):
        portfolio = MagicMock()
        # Create 5 positions
        portfolio.get_all_positions.return_value = {
            f"strat{i}:BTCUSDT": _make_position() for i in range(5)
        }
        cache = MagicMock()
        cache.get_all_positions.return_value = {}
        node = _make_node(portfolio=portfolio, cache=cache)
        deps.register_node("test", node)

        res = client.get("/api/v1/trades/test?limit=3")
        assert res.status_code == 200
        assert len(res.json()) <= 3

    def test_ai_action_annotation(self, client):
        pos = _make_position()
        portfolio = MagicMock()
        portfolio.get_all_positions.return_value = {"ma_cross:BTCUSDT": pos}
        cache = MagicMock()
        cache.get_all_positions.return_value = {}

        # Mock AI audit log with a matching entry
        ai_engine = MagicMock()
        ai_engine._audit.recent.return_value = [
            {
                "ts_iso": "2024-01-23T10:00:00+00:00",
                "event_type": "action_executed",
                "data": {
                    "instrument_id": "BTCUSDT",
                    "action_type": "PAUSE_STRATEGY",
                },
            }
        ]

        node = _make_node(portfolio=portfolio, cache=cache)
        node._ai_autonomy = ai_engine
        deps.register_node("test", node)

        res = client.get("/api/v1/trades/test")
        assert res.status_code == 200
        data = res.json()
        assert len(data) == 1
        assert data[0]["ai_action"] == "PAUSE_STRATEGY"
