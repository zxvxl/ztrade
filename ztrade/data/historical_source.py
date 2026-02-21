"""HistoricalDataSource — Parquet-backed historical K-line source for backtest.

Reference: SYSTEM_ARCHITECTURE_v7.md §7.3, ADR-018

Storage layout:
    data/candles/{instrument_id}/{interval}/*.parquet

Parquet schema (expected columns):
    open_time  : int64  (ms epoch, bar open)
    open       : string | float  (converted to Decimal)
    high       : string | float
    low        : string | float
    close      : string | float
    volume     : string | float
    close_time : int64  (ms epoch, bar close)

Implements IDataSource (synchronous subset for backtest use).
"""

from __future__ import annotations

import logging
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

from ztrade.core.events.market import CandleEvent

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)

# Root directory for historical candle files (relative to project root)
_DEFAULT_DATA_ROOT = Path("data/candles")


class HistoricalDataSource:
    """Reads Parquet candle files for backtesting.

    This class is NOT async; it returns data synchronously so the
    BacktestEngine can drive time deterministically.

    Example:
        source = HistoricalDataSource()
        candles = source.get_candles("BTCUSDT", "1m", 1_700_000_000_000, 1_700_086_400_000)
        for candle in candles:
            engine.on_raw_candle(candle)
    """

    def __init__(self, data_root: Path | str | None = None) -> None:
        self._root = Path(data_root) if data_root else _DEFAULT_DATA_ROOT

    def get_candles(
        self,
        instrument_id: str,
        interval: str,
        start_ms: int,
        end_ms: int,
    ) -> list[CandleEvent]:
        """Load candles for the given instrument/interval within [start_ms, end_ms].

        Args:
            instrument_id: e.g. "BTCUSDT"
            interval:       e.g. "1m", "5m", "1h"
            start_ms:       Inclusive start time (epoch ms)
            end_ms:         Inclusive end time (epoch ms)

        Returns:
            Sorted list of CandleEvent objects within the time window.

        Raises:
            FileNotFoundError: If no parquet files exist for the pair.
            ImportError: If pyarrow / pandas is not installed.
        """
        try:
            import pandas as pd
        except ImportError as exc:
            raise ImportError(
                "pandas is required for HistoricalDataSource. "
                "Install with: pip install pandas pyarrow"
            ) from exc

        directory = self._root / instrument_id / interval
        if not directory.exists():
            raise FileNotFoundError(
                f"No historical data directory: {directory}. "
                f"Expected layout: data/candles/{instrument_id}/{interval}/*.parquet"
            )

        parquet_files = sorted(directory.glob("*.parquet"))
        if not parquet_files:
            raise FileNotFoundError(f"No parquet files found in {directory}")

        frames = []
        for path in parquet_files:
            try:
                df = pd.read_parquet(path)
                frames.append(df)
            except Exception:
                logger.warning("Failed to read parquet file %s", path, exc_info=True)

        if not frames:
            return []

        data = pd.concat(frames, ignore_index=True)

        # Normalise column names to lowercase
        data.columns = [c.lower() for c in data.columns]

        # Support both open_time / ts_open column names
        time_col = "open_time" if "open_time" in data.columns else "ts_open"
        close_col = "close_time" if "close_time" in data.columns else "ts_close"

        # Filter to requested window
        mask = (data[time_col] >= start_ms) & (data[time_col] <= end_ms)
        data = data[mask].sort_values(time_col).reset_index(drop=True)

        candles: list[CandleEvent] = []
        for row in data.itertuples(index=False):
            try:
                candles.append(
                    CandleEvent(
                        instrument_id=instrument_id,
                        interval=interval,
                        open=Decimal(str(getattr(row, "open"))),
                        high=Decimal(str(getattr(row, "high"))),
                        low=Decimal(str(getattr(row, "low"))),
                        close=Decimal(str(getattr(row, "close"))),
                        volume=Decimal(str(getattr(row, "volume"))),
                        ts_open=int(getattr(row, time_col)),
                        ts_close=int(getattr(row, close_col)),
                        is_closed=True,
                    )
                )
            except Exception:
                logger.warning("Skipping malformed row: %s", row, exc_info=True)

        logger.info(
            "Loaded %d candles for %s/%s [%d, %d]",
            len(candles),
            instrument_id,
            interval,
            start_ms,
            end_ms,
        )
        return candles

    def list_instruments(self) -> list[str]:
        """Return all instrument IDs with available data."""
        if not self._root.exists():
            return []
        return [p.name for p in self._root.iterdir() if p.is_dir()]

    def list_intervals(self, instrument_id: str) -> list[str]:
        """Return all available intervals for an instrument."""
        instrument_dir = self._root / instrument_id
        if not instrument_dir.exists():
            return []
        return [p.name for p in instrument_dir.iterdir() if p.is_dir()]
