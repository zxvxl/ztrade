"""Unit tests for SystemClock and SimulatedClock."""

from datetime import datetime, timezone

import pytest

from ztrade.infra.clock import SimulatedClock, SystemClock


class TestSystemClock:

    def test_utc_now_returns_datetime(self):
        clock = SystemClock()
        t = clock.utc_now()
        assert isinstance(t, datetime)
        assert t.tzinfo is not None

    def test_timestamp_ms_returns_int(self):
        clock = SystemClock()
        ts = clock.timestamp_ms()
        assert isinstance(ts, int)
        assert ts > 0

    def test_timestamp_ms_approx_matches_utc_now(self):
        clock = SystemClock()
        ts = clock.timestamp_ms()
        dt = clock.utc_now()
        dt_ms = int(dt.timestamp() * 1000)
        # Allow 100ms tolerance for test execution time
        assert abs(ts - dt_ms) < 100


class TestSimulatedClock:

    def test_default_start_time(self):
        clock = SimulatedClock()
        t = clock.utc_now()
        assert t.year == 2020

    def test_custom_start_time(self):
        start = datetime(2024, 1, 15, 12, 0, 0, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time=start)
        assert clock.utc_now() == start

    def test_naive_start_time_gets_utc(self):
        naive = datetime(2024, 6, 1, 0, 0, 0)
        clock = SimulatedClock(start_time=naive)
        assert clock.utc_now().tzinfo is not None

    def test_advance_by(self):
        start = datetime(2024, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time=start)
        clock.advance_by(60.0)  # 60 seconds
        t = clock.utc_now()
        assert t.minute == 1
        assert t.second == 0

    def test_advance_by_fractional_seconds(self):
        start = datetime(2024, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time=start)
        clock.advance_by(0.5)
        ts_ms = clock.timestamp_ms()
        start_ms = int(start.timestamp() * 1000)
        assert ts_ms == start_ms + 500

    def test_advance_to(self):
        start = datetime(2024, 1, 1, tzinfo=timezone.utc)
        target = datetime(2024, 6, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time=start)
        clock.advance_to(target)
        assert clock.utc_now() == target

    def test_advance_to_same_time_ok(self):
        start = datetime(2024, 1, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time=start)
        clock.advance_to(start)  # same time — should not raise

    def test_advance_backward_raises(self):
        start = datetime(2024, 6, 1, tzinfo=timezone.utc)
        past = datetime(2024, 1, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time=start)
        with pytest.raises(ValueError):
            clock.advance_to(past)

    def test_advance_by_negative_raises(self):
        clock = SimulatedClock()
        with pytest.raises(ValueError):
            clock.advance_by(-1.0)

    def test_timestamp_ms_consistent_with_utc_now(self):
        start = datetime(2024, 1, 1, tzinfo=timezone.utc)
        clock = SimulatedClock(start_time=start)
        ts = clock.timestamp_ms()
        expected_ms = int(start.timestamp() * 1000)
        assert ts == expected_ms

    def test_multiple_advances(self):
        clock = SimulatedClock(start_time=datetime(2024, 1, 1, tzinfo=timezone.utc))
        clock.advance_by(3600)   # +1 hour
        clock.advance_by(3600)   # +1 hour
        assert clock.utc_now().hour == 2
