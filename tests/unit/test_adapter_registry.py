"""Unit tests for the AdapterRegistry (ztrade/adapters/registry.py)."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from ztrade.adapters.registry import AdapterRegistry, get_registry


# ── Fixtures ──────────────────────────────────────────────────────────────────

def _make_registry() -> AdapterRegistry:
    """Return a fresh, empty registry (no auto-registration)."""
    return AdapterRegistry()


def _dummy_executor_factory(cfg: dict):
    mock = MagicMock()
    mock._cfg = cfg
    return mock


def _dummy_md_factory(symbols, data_engine, connection_manager=None, config=None):
    mock = MagicMock()
    mock._symbols = symbols
    mock._config = config
    return mock


# ── Registration ──────────────────────────────────────────────────────────────

class TestRegistration:
    def test_register_executor_lowercase(self):
        reg = _make_registry()
        reg.register_executor("OKX", _dummy_executor_factory)
        assert "okx" in reg.registered_executors

    def test_register_md_adapter_lowercase(self):
        reg = _make_registry()
        reg.register_md_adapter("Binance", _dummy_md_factory)
        assert "binance" in reg.registered_md_adapters

    def test_supported_exchanges_intersection(self):
        reg = _make_registry()
        reg.register_executor("okx", _dummy_executor_factory)
        reg.register_md_adapter("okx", _dummy_md_factory)
        reg.register_executor("binance", _dummy_executor_factory)
        # binance has no MD adapter → not in supported_exchanges
        assert reg.supported_exchanges == ["okx"]

    def test_overwrite_registration(self):
        reg = _make_registry()
        factory1 = MagicMock()
        factory2 = MagicMock()
        reg.register_executor("okx", factory1)
        reg.register_executor("okx", factory2)
        # Latest registration wins
        reg.create_executor("okx", "live", {})
        factory2.assert_called_once()
        factory1.assert_not_called()


# ── create_executor ───────────────────────────────────────────────────────────

class TestCreateExecutor:
    def test_paper_mode_returns_none(self):
        reg = _make_registry()
        reg.register_executor("okx", _dummy_executor_factory)
        result = reg.create_executor("okx", "paper", {})
        assert result is None

    def test_live_mode_returns_instance(self):
        reg = _make_registry()
        reg.register_executor("okx", _dummy_executor_factory)
        result = reg.create_executor("okx", "live", {"okx_api_key": "k"})
        assert result is not None
        assert result._cfg == {"okx_api_key": "k"}

    def test_unknown_exchange_returns_none(self):
        reg = _make_registry()
        result = reg.create_executor("bybit", "live", {})
        assert result is None

    def test_factory_exception_returns_none(self):
        reg = _make_registry()

        def bad_factory(cfg):
            raise RuntimeError("connection refused")

        reg.register_executor("okx", bad_factory)
        result = reg.create_executor("okx", "live", {})
        assert result is None

    def test_config_passed_to_factory(self):
        reg = _make_registry()
        received = {}

        def capturing_factory(cfg):
            received.update(cfg)
            return MagicMock()

        reg.register_executor("okx", capturing_factory)
        reg.create_executor("okx", "live", {"okx_api_key": "mykey", "okx_demo": True})
        assert received["okx_api_key"] == "mykey"
        assert received["okx_demo"] is True


# ── create_md_adapter ─────────────────────────────────────────────────────────

class TestCreateMdAdapter:
    def test_paper_mode_still_returns_md_adapter(self):
        """MD adapter is needed in paper mode for market data."""
        reg = _make_registry()
        reg.register_md_adapter("okx", _dummy_md_factory)
        result = reg.create_md_adapter("okx", "paper", ["BTC-USDT"], MagicMock())
        assert result is not None

    def test_empty_symbols_returns_none(self):
        reg = _make_registry()
        reg.register_md_adapter("okx", _dummy_md_factory)
        result = reg.create_md_adapter("okx", "live", [], MagicMock())
        assert result is None

    def test_live_with_symbols_returns_instance(self):
        reg = _make_registry()
        reg.register_md_adapter("okx", _dummy_md_factory)
        de = MagicMock()
        result = reg.create_md_adapter("okx", "live", ["BTC-USDT"], de)
        assert result is not None
        assert result._symbols == ["BTC-USDT"]

    def test_unknown_exchange_returns_none(self):
        reg = _make_registry()
        result = reg.create_md_adapter("bybit", "live", ["BTC-USDT"], MagicMock())
        assert result is None

    def test_factory_exception_returns_none(self):
        reg = _make_registry()

        def bad_factory(**kwargs):
            raise RuntimeError("ws error")

        reg.register_md_adapter("okx", bad_factory)
        result = reg.create_md_adapter("okx", "live", ["BTC-USDT"], MagicMock())
        assert result is None

    def test_config_and_connection_manager_forwarded(self):
        reg = _make_registry()
        captured = {}

        def capturing_factory(symbols, data_engine, connection_manager=None, config=None):
            captured["symbols"] = symbols
            captured["connection_manager"] = connection_manager
            captured["config"] = config
            return MagicMock()

        reg.register_md_adapter("okx", capturing_factory)
        cm = MagicMock()
        reg.create_md_adapter(
            "okx", "live", ["ETH-USDT"], MagicMock(),
            connection_manager=cm, config={"okx_demo": True}
        )
        assert captured["symbols"] == ["ETH-USDT"]
        assert captured["connection_manager"] is cm
        assert captured["config"] == {"okx_demo": True}


# ── Global singleton ──────────────────────────────────────────────────────────

class TestGlobalRegistry:
    def test_get_registry_returns_same_instance(self):
        r1 = get_registry()
        r2 = get_registry()
        assert r1 is r2

    def test_auto_register_populates_okx(self):
        """OKX adapters are available (okx_md.py + okx_executor.py exist)."""
        reg = get_registry()
        assert "okx" in reg.registered_executors
        assert "okx" in reg.registered_md_adapters

    def test_auto_register_populates_binance(self):
        """Binance adapters are available (binance_md.py + binance_executor.py exist)."""
        reg = get_registry()
        assert "binance" in reg.registered_executors
        assert "binance" in reg.registered_md_adapters

    def test_supported_exchanges_includes_okx_and_binance(self):
        reg = get_registry()
        supported = reg.supported_exchanges
        assert "okx" in supported
        assert "binance" in supported
