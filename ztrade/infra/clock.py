"""Clock implementations for Z-Trade.

Reference: SYSTEM_ARCHITECTURE_v7.md §7.6 (时钟规则)

Rules:
- All components obtain time through IClock, never datetime.now() directly.
- IClock is provided by TradingContext and injected at component init.
- This ensures backtest determinism and live/backtest code parity.
"""

from __future__ import annotations

from datetime import datetime, timezone

from ztrade.core.interfaces import IClock


class SystemClock(IClock):
    """Real system clock for Live and Paper modes.

    Returns UTC time from the system clock.
    """

    def utc_now(self) -> datetime:
        return datetime.now(timezone.utc)

    def timestamp_ms(self) -> int:
        return int(datetime.now(timezone.utc).timestamp() * 1000)


class SimulatedClock(IClock):
    """Manually advanceable clock for Backtest mode.

    Time only moves forward when explicitly set via `advance_to()` or `advance_by()`.
    This gives the backtest engine full control over time progression.
    """

    def __init__(self, start_time: datetime | None = None) -> None:
        if start_time is not None and start_time.tzinfo is None:
            start_time = start_time.replace(tzinfo=timezone.utc)
        self._current_time: datetime = start_time or datetime(
            2020, 1, 1, tzinfo=timezone.utc
        )

    def utc_now(self) -> datetime:
        return self._current_time

    def timestamp_ms(self) -> int:
        return int(self._current_time.timestamp() * 1000)

    def advance_to(self, time: datetime) -> None:
        """Advance clock to a specific point in time.

        Args:
            time: Target time (must be >= current time).

        Raises:
            ValueError: If target time is before current time.
        """
        if time.tzinfo is None:
            time = time.replace(tzinfo=timezone.utc)
        if time < self._current_time:
            raise ValueError(
                f"Cannot move clock backward: {time} < {self._current_time}"
            )
        self._current_time = time

    def advance_by(self, seconds: float) -> None:
        """Advance clock by a number of seconds.

        Args:
            seconds: Number of seconds to advance (must be >= 0).

        Raises:
            ValueError: If seconds is negative.
        """
        if seconds < 0:
            raise ValueError(f"Cannot advance by negative seconds: {seconds}")
        from datetime import timedelta

        self._current_time += timedelta(seconds=seconds)
