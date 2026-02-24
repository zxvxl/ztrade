"""Rate limiter — token bucket implementation for API rate limiting.

Reference: ADR-020 (API Rate Limiting)

Usage:
    limiter = TokenBucketRateLimiter(rate=20, per_seconds=2.0)
    limiter.acquire()  # blocks until token available

Exchange defaults:
    OKX:     20 requests / 2 seconds
    Binance: 50 requests / 10 seconds
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Optional

logger = logging.getLogger(__name__)


class TokenBucketRateLimiter:
    """Token bucket rate limiter with blocking acquire.

    Args:
        rate: Number of tokens to add per time period.
        per_seconds: Time period in seconds.
        max_burst: Maximum bucket size (defaults to rate).
    """

    def __init__(
        self,
        rate: int,
        per_seconds: float,
        max_burst: Optional[int] = None,
    ) -> None:
        self._rate = rate
        self._per_seconds = per_seconds
        self._max_burst = max_burst or rate
        self._tokens = float(self._max_burst)
        self._last_update = time.monotonic()
        self._lock = threading.Lock()

    def acquire(self, tokens: int = 1, timeout: Optional[float] = None) -> bool:
        """Acquire tokens from the bucket.

        Blocks until tokens are available or timeout is reached.

        Args:
            tokens: Number of tokens to acquire (default 1).
            timeout: Maximum time to wait in seconds (None = block forever).

        Returns:
            True if tokens were acquired, False if timeout.
        """
        deadline = None if timeout is None else time.monotonic() + timeout

        while True:
            with self._lock:
                now = time.monotonic()
                elapsed = now - self._last_update

                # Add tokens based on elapsed time
                self._tokens += elapsed * (self._rate / self._per_seconds)
                self._tokens = min(self._tokens, self._max_burst)
                self._last_update = now

                if self._tokens >= tokens:
                    self._tokens -= tokens
                    return True

                # Calculate wait time for next token
                tokens_needed = tokens - self._tokens
                wait_time = tokens_needed * (self._per_seconds / self._rate)

            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                wait_time = min(wait_time, remaining)

            time.sleep(wait_time)

    def try_acquire(self, tokens: int = 1) -> bool:
        """Try to acquire tokens without blocking.

        Returns:
            True if tokens were acquired, False otherwise.
        """
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_update

            self._tokens += elapsed * (self._rate / self._per_seconds)
            self._tokens = min(self._tokens, self._max_burst)
            self._last_update = now

            if self._tokens >= tokens:
                self._tokens -= tokens
                return True
            return False


# Predefined limiters for exchanges
class ExchangeRateLimiters:
    """Factory for exchange-specific rate limiters."""

    @staticmethod
    def okx() -> TokenBucketRateLimiter:
        """OKX: 20 requests per 2 seconds."""
        return TokenBucketRateLimiter(rate=20, per_seconds=2.0)

    @staticmethod
    def binance() -> TokenBucketRateLimiter:
        """Binance: 50 requests per 10 seconds."""
        return TokenBucketRateLimiter(rate=50, per_seconds=10.0)

    @classmethod
    def for_exchange(cls, exchange: str) -> TokenBucketRateLimiter:
        """Get rate limiter for exchange name."""
        exchange = exchange.lower()
        if exchange == "okx":
            return cls.okx()
        if exchange == "binance":
            return cls.binance()
        # Default conservative limiter
        return TokenBucketRateLimiter(rate=10, per_seconds=1.0)
