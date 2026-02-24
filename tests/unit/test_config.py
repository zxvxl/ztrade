"""Tests for TradingConfig."""
import os
import tempfile
import pytest
from ztrade.core.config import TradingConfig


class TestTradingConfig:
    def test_default_values(self):
        cfg = TradingConfig()
        assert cfg.exchange == "okx"
        assert cfg.mode == "paper"
        assert cfg.log_level == "INFO"
        assert cfg.symbols == []
        assert cfg.redis_url is None

    def test_invalid_mode_raises(self):
        with pytest.raises(Exception):
            TradingConfig(mode="invalid")

    def test_valid_modes(self):
        assert TradingConfig(mode="paper").mode == "paper"
        assert TradingConfig(mode="live").mode == "live"

    def test_from_env(self, monkeypatch):
        monkeypatch.setenv("ZTRADE_EXCHANGE", "okx")
        monkeypatch.setenv("ZTRADE_MODE", "live")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
        cfg = TradingConfig.from_env()
        assert cfg.exchange == "okx"
        assert cfg.mode == "live"
        assert cfg.anthropic_api_key == "sk-test"

    def test_from_yaml(self, tmp_path):
        yaml_file = tmp_path / "config.yaml"
        yaml_file.write_text("exchange: binance\nmode: paper\nsymbols:\n  - BTCUSDT\n")
        cfg = TradingConfig.from_yaml(str(yaml_file))
        assert cfg.exchange == "binance"
        assert cfg.symbols == ["BTCUSDT"]

    def test_bybit_exchange_rejected(self):
        with pytest.raises(Exception, match="exchange must be one of"):
            TradingConfig(exchange="bybit")

    def test_symbols_default_empty(self):
        cfg = TradingConfig()
        assert isinstance(cfg.symbols, list)
        assert len(cfg.symbols) == 0
