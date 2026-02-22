"""Unit tests for WebAPI authentication."""

from __future__ import annotations

import hashlib
import hmac

import pytest
from fastapi.testclient import TestClient

from ztrade.webapi import deps
from ztrade.webapi.app import app
from ztrade.webapi.auth import verify_webhook_signature


# ── Fixtures ──────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def clear_registry():
    deps._node_registry.clear()
    deps._redis_client = None
    yield
    deps._node_registry.clear()
    deps._redis_client = None


@pytest.fixture()
def client():
    return TestClient(app, raise_server_exceptions=False)


# ── Helper ────────────────────────────────────────────────────────────────

def _make_sig(payload: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


# ── API Key tests ─────────────────────────────────────────────────────────

class TestApiKeyAuth:
    def test_no_env_key_allows_all_requests(self, client, monkeypatch):
        """When ZTRADE_API_KEY is not set, requests pass without a key."""
        monkeypatch.delenv("ZTRADE_API_KEY", raising=False)
        resp = client.get("/health")
        assert resp.status_code == 200

    def test_no_header_returns_401_when_key_configured(self, client, monkeypatch):
        """Missing X-Api-Key returns 401 when ZTRADE_API_KEY is set."""
        monkeypatch.setenv("ZTRADE_API_KEY", "secret-key")
        resp = client.get("/api/v1/nodes")
        assert resp.status_code == 401

    def test_wrong_key_returns_401(self, client, monkeypatch):
        """Wrong API key returns 401."""
        monkeypatch.setenv("ZTRADE_API_KEY", "secret-key")
        resp = client.get("/api/v1/nodes", headers={"X-Api-Key": "wrong-key"})
        assert resp.status_code == 401

    def test_correct_key_returns_200(self, client, monkeypatch):
        """Correct API key returns 200."""
        monkeypatch.setenv("ZTRADE_API_KEY", "secret-key")
        resp = client.get("/api/v1/nodes", headers={"X-Api-Key": "secret-key"})
        assert resp.status_code == 200

    def test_health_endpoint_does_not_require_auth(self, client, monkeypatch):
        """Health endpoint is always accessible — no auth needed."""
        monkeypatch.setenv("ZTRADE_API_KEY", "secret-key")
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"


# ── Webhook Signature tests ───────────────────────────────────────────────

class TestWebhookSignature:
    _PAYLOAD = b'{"strategy":"ma_cross","exchange":"binance","instrument_id":"BTCUSDT","action":"LONG","price":42000}'

    def test_no_secret_env_passes_without_signature(self, client, monkeypatch):
        """When ZTRADE_WEBHOOK_SECRET is not set, webhook returns 403 (disabled)."""
        monkeypatch.delenv("ZTRADE_WEBHOOK_SECRET", raising=False)
        resp = client.post(
            "/api/v1/webhook/tradingview",
            content=self._PAYLOAD,
            headers={"Content-Type": "application/json"},
        )
        # Security requirement: webhook is disabled when no secret is configured
        assert resp.status_code == 403

    def test_correct_signature_returns_non_403(self, client, monkeypatch):
        """Valid HMAC-SHA256 signature is accepted."""
        secret = "webhook-secret"
        monkeypatch.setenv("ZTRADE_WEBHOOK_SECRET", secret)
        sig = _make_sig(self._PAYLOAD, secret)
        resp = client.post(
            "/api/v1/webhook/tradingview",
            content=self._PAYLOAD,
            headers={"Content-Type": "application/json", "X-Webhook-Signature": sig},
        )
        assert resp.status_code != 403

    def test_wrong_signature_returns_403(self, client, monkeypatch):
        """Invalid signature returns 403."""
        monkeypatch.setenv("ZTRADE_WEBHOOK_SECRET", "correct-secret")
        resp = client.post(
            "/api/v1/webhook/tradingview",
            content=self._PAYLOAD,
            headers={
                "Content-Type": "application/json",
                "X-Webhook-Signature": "sha256=badhash",
            },
        )
        assert resp.status_code == 403


# ── verify_webhook_signature unit tests ──────────────────────────────────

class TestVerifyWebhookSignature:
    def test_correct_signature_returns_true(self):
        payload = b"hello world"
        secret = "my-secret"
        sig = _make_sig(payload, secret)
        assert verify_webhook_signature(payload, sig, secret) is True

    def test_wrong_signature_returns_false(self):
        assert verify_webhook_signature(b"hello", "sha256=badhash", "secret") is False

    def test_missing_prefix_returns_false(self):
        payload = b"data"
        secret = "s"
        digest = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
        assert verify_webhook_signature(payload, digest, secret) is False  # no "sha256=" prefix
