"""TradingConfig — Pydantic model for Z-Trade node configuration."""
from __future__ import annotations

import os
from typing import Optional

from pydantic import BaseModel, Field, field_validator


class TradingConfig(BaseModel):
    # ── Core ──────────────────────────────────────────────────────────────────
    exchange: str = "okx"
    mode: str = "paper"
    log_level: str = "INFO"
    symbols: list[str] = []
    strategies: list[dict] = Field(default_factory=list)

    # ── Infrastructure ────────────────────────────────────────────────────────
    redis_url: Optional[str] = None
    audit_log: str = "logs/ai_audit.jsonl"

    # ── WebAPI ────────────────────────────────────────────────────────────────
    api_key: Optional[str] = None          # ZTRADE_API_KEY — admin UI auth
    webhook_secret: Optional[str] = None   # ZTRADE_WEBHOOK_SECRET

    # ── OKX credentials ───────────────────────────────────────────────────────
    okx_api_key: Optional[str] = None
    okx_api_secret: Optional[str] = None
    okx_passphrase: Optional[str] = None
    okx_demo: bool = False                 # True → paper-trading sandbox

    # ── Binance credentials ───────────────────────────────────────────────────
    binance_api_key: Optional[str] = None
    binance_api_secret: Optional[str] = None

    # ── Bybit credentials (future) ────────────────────────────────────────────
    bybit_api_key: Optional[str] = None
    bybit_api_secret: Optional[str] = None
    bybit_passphrase: Optional[str] = None

    # ── AI layer ──────────────────────────────────────────────────────────────
    anthropic_api_key: Optional[str] = None
    telegram_token: Optional[str] = None
    telegram_chat_id: Optional[str] = None

    # ── Validators ────────────────────────────────────────────────────────────

    @field_validator("mode")
    @classmethod
    def validate_mode(cls, v: str) -> str:
        if v not in ("paper", "live"):
            raise ValueError(f"mode must be 'paper' or 'live', got {v!r}")
        return v

    @field_validator("exchange")
    @classmethod
    def validate_exchange(cls, v: str) -> str:
        supported = {"okx", "binance", "bybit"}
        if v.lower() not in supported:
            raise ValueError(f"exchange must be one of {supported}, got {v!r}")
        return v.lower()

    # ── Constructors ──────────────────────────────────────────────────────────

    @classmethod
    def from_yaml(cls, path: str) -> "TradingConfig":
        """Load config from a YAML file."""
        import yaml  # pyyaml
        with open(path) as f:
            data = yaml.safe_load(f)
        return cls(**(data or {}))

    @classmethod
    def from_env(cls) -> "TradingConfig":
        """Load config from environment variables."""
        
        # Parse comma-separated symbols
        symbols_str = os.getenv("ZTRADE_SYMBOLS", "")
        symbols = [s.strip() for s in symbols_str.split(",")] if symbols_str else []
        
        return cls(
            exchange=os.getenv("ZTRADE_EXCHANGE", "okx"),
            mode=os.getenv("ZTRADE_MODE", "paper"),
            symbols=symbols,
            redis_url=os.getenv("REDIS_URL"),
            api_key=os.getenv("ZTRADE_API_KEY"),
            webhook_secret=os.getenv("ZTRADE_WEBHOOK_SECRET"),
            # OKX
            okx_api_key=os.getenv("OKX_API_KEY"),
            okx_api_secret=os.getenv("OKX_API_SECRET"),
            okx_passphrase=os.getenv("OKX_PASSPHRASE"),
            okx_demo=os.getenv("OKX_DEMO", "false").lower() == "true",
            # Binance
            binance_api_key=os.getenv("BINANCE_API_KEY"),
            binance_api_secret=os.getenv("BINANCE_API_SECRET"),
            # Bybit
            bybit_api_key=os.getenv("BYBIT_API_KEY"),
            bybit_api_secret=os.getenv("BYBIT_API_SECRET"),
            bybit_passphrase=os.getenv("BYBIT_PASSPHRASE"),
            # AI
            anthropic_api_key=os.getenv("ANTHROPIC_API_KEY"),
            telegram_token=os.getenv("TELEGRAM_TOKEN"),
            telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID"),
        )

    def to_node_config(self) -> dict:
        """Convert to the dict format expected by TradingNode(config=...).

        Returns ALL exchange credentials so the adapter registry can pick
        what it needs for the configured exchange — no code change required
        when switching exchanges.
        """
        return {
            "symbols":   self.symbols,
            "strategies": self.strategies,
            "log_level": self.log_level,
            # OKX
            "okx_api_key":    self.okx_api_key,
            "okx_api_secret": self.okx_api_secret,
            "okx_passphrase": self.okx_passphrase,
            "okx_demo":       self.okx_demo,
            # Binance
            "binance_api_key":    self.binance_api_key,
            "binance_api_secret": self.binance_api_secret,
            # Bybit
            "bybit_api_key":    self.bybit_api_key,
            "bybit_api_secret": self.bybit_api_secret,
            "bybit_passphrase": self.bybit_passphrase,
            # AI
            "anthropic_api_key": self.anthropic_api_key,
            "telegram_token":    self.telegram_token,
            "telegram_chat_id":  self.telegram_chat_id,
            "audit_log":         self.audit_log,
        }
