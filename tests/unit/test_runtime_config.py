"""Unit tests for RuntimeConfig and config API routes."""

from __future__ import annotations

import threading
import pytest

from ztrade.infra.runtime_config import RuntimeConfig, DEFAULTS, PARAM_LIMITS


# ── RuntimeConfig unit tests ──────────────────────────────────────────────


class TestRuntimeConfigDefaults:
    def test_defaults_match_expected(self):
        rt = RuntimeConfig()
        assert rt.get("max_daily_loss_pct") == 5.0
        assert rt.get("single_risk_pct") == 2.0
        assert rt.get("max_symbol_position_pct") == 30.0
        assert rt.get("symbol_daily_loss_pct") == 3.0
        assert rt.get("max_margin_utilization") == 80.0
        assert rt.get("same_dir_exposure_pct") == 50.0

    def test_get_unknown_key_returns_default(self):
        rt = RuntimeConfig()
        assert rt.get("nonexistent", 99.9) == 99.9
        assert rt.get("nonexistent") is None

    def test_get_all_returns_all_defaults(self):
        rt = RuntimeConfig()
        all_params = rt.get_all()
        for key in DEFAULTS:
            assert key in all_params


class TestRuntimeConfigSetGet:
    def test_set_and_get_single_value(self):
        rt = RuntimeConfig()
        rt.set("max_daily_loss_pct", 3.0)
        assert rt.get("max_daily_loss_pct") == 3.0

    def test_update_batch(self):
        rt = RuntimeConfig()
        rt.update({"max_daily_loss_pct": 3.5, "max_margin_utilization": 70.0})
        assert rt.get("max_daily_loss_pct") == 3.5
        assert rt.get("max_margin_utilization") == 70.0

    def test_reset_to_defaults(self):
        rt = RuntimeConfig()
        rt.set("max_daily_loss_pct", 1.0)
        rt.reset_to_defaults()
        assert rt.get("max_daily_loss_pct") == DEFAULTS["max_daily_loss_pct"]

    def test_get_all_reflects_updates(self):
        rt = RuntimeConfig()
        rt.set("max_daily_loss_pct", 7.0)
        params = rt.get_all()
        assert params["max_daily_loss_pct"] == 7.0

    def test_get_all_is_copy(self):
        rt = RuntimeConfig()
        params = rt.get_all()
        params["max_daily_loss_pct"] = 999
        assert rt.get("max_daily_loss_pct") == DEFAULTS["max_daily_loss_pct"]


class TestRuntimeConfigRedis:
    def test_set_writes_to_redis(self):
        from unittest.mock import MagicMock
        mock_redis = MagicMock()
        mock_redis.exists.return_value = False
        mock_redis.hgetall.return_value = {}
        rt = RuntimeConfig(redis_client=mock_redis, node_id="test_paper")
        rt.set("max_daily_loss_pct", 4.0)
        mock_redis.hset.assert_called_with(
            "config:test_paper:risk", "max_daily_loss_pct", "4.0"
        )

    def test_load_from_redis_on_init(self):
        from unittest.mock import MagicMock
        mock_redis = MagicMock()
        mock_redis.exists.return_value = True
        mock_redis.hgetall.return_value = {
            b"max_daily_loss_pct": b"3.5",
            b"max_margin_utilization": b"70.0",
        }
        rt = RuntimeConfig(redis_client=mock_redis, node_id="test_paper")
        assert rt.get("max_daily_loss_pct") == 3.5
        assert rt.get("max_margin_utilization") == 70.0

    def test_redis_failure_is_nonfatal(self):
        from unittest.mock import MagicMock
        mock_redis = MagicMock()
        mock_redis.exists.side_effect = Exception("Redis down")
        rt = RuntimeConfig(redis_client=mock_redis, node_id="test_paper")
        # Should still have defaults
        assert rt.get("max_daily_loss_pct") == DEFAULTS["max_daily_loss_pct"]

    def test_legacy_exchange_kwarg_compat(self):
        from unittest.mock import MagicMock
        mock_redis = MagicMock()
        mock_redis.exists.return_value = False
        mock_redis.hgetall.return_value = {}
        # Using legacy exchange= kwarg
        rt = RuntimeConfig(redis_client=mock_redis, exchange="test")
        assert rt._redis_key == "config:test:risk"

    def test_migration_from_old_key(self):
        from unittest.mock import MagicMock, call
        mock_redis = MagicMock()
        # New key does not exist, old key exists
        mock_redis.exists.side_effect = lambda k: k == "ztrade:runtime_config:test"
        mock_redis.hgetall.return_value = {
            b"max_daily_loss_pct": b"3.0",
        }
        rt = RuntimeConfig(redis_client=mock_redis, node_id="test_paper")
        # Should have migrated
        assert rt.get("max_daily_loss_pct") == 3.0
        mock_redis.hmset.assert_called_once()
        mock_redis.delete.assert_called_with("ztrade:runtime_config:test")


class TestRuntimeConfigConcurrency:
    def test_concurrent_set_is_safe(self):
        rt = RuntimeConfig()
        errors: list[Exception] = []

        def writer(value: float) -> None:
            try:
                for _ in range(100):
                    rt.set("max_daily_loss_pct", value)
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=writer, args=(float(i + 1),)) for i in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(errors) == 0
        # Final value should be one of the written values
        val = rt.get("max_daily_loss_pct")
        assert isinstance(val, float)


# ── Config API route tests ────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def clear_registry():
    from ztrade.webapi import deps
    deps._node_registry.clear()
    yield
    deps._node_registry.clear()


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient
    from ztrade.webapi.app import app
    return TestClient(app)


@pytest.fixture()
def node_with_config():
    from unittest.mock import MagicMock
    from ztrade.webapi import deps
    from ztrade.trading_node.node import NodeState

    rt = RuntimeConfig()
    node = MagicMock()
    node.state = NodeState.RUNNING
    node._mode = "paper"
    node._connection_manager = None
    node._runtime_config = rt
    node._risk_engine = MagicMock()

    deps.register_node("test", node)
    return node, rt


class TestConfigAPI:
    def test_get_config_returns_params(self, client, node_with_config):
        res = client.get("/api/v1/config/test")
        assert res.status_code == 200
        data = res.json()["data"]
        assert data["exchange"] == "test"
        assert "max_daily_loss_pct" in data["params"]
        assert data["params"]["max_daily_loss_pct"] == 5.0

    def test_get_config_node_not_found(self, client):
        res = client.get("/api/v1/config/unknown")
        assert res.status_code == 404

    def test_put_config_updates_params(self, client, node_with_config):
        node, rt = node_with_config
        res = client.put(
            "/api/v1/config/test",
            json={"params": {"max_daily_loss_pct": 3.0, "max_margin_utilization": 70.0}},
        )
        assert res.status_code == 200
        data = res.json()["data"]
        assert data["params"]["max_daily_loss_pct"] == 3.0
        assert data["params"]["max_margin_utilization"] == 70.0
        # Risk engine update_params should have been called
        node._risk_engine.update_params.assert_called()

    def test_put_config_invalid_param_rejected(self, client, node_with_config):
        res = client.put(
            "/api/v1/config/test",
            json={"params": {"max_daily_loss_pct": 999.0}},  # out of range
        )
        assert res.status_code == 422

    def test_put_config_unknown_param_rejected(self, client, node_with_config):
        res = client.put(
            "/api/v1/config/test",
            json={"params": {"nonexistent_param": 5.0}},
        )
        assert res.status_code == 422

    def test_param_limits_cover_all_defaults(self):
        """All DEFAULTS keys have limits defined."""
        for key in DEFAULTS:
            assert key in PARAM_LIMITS, f"Missing PARAM_LIMITS entry for '{key}'"
