"""InstrumentProvider — in-memory instrument specification cache.

Reference: SYSTEM_ARCHITECTURE_v7.md §4.3 (Instrument)

Provides default instrument specs for known trading pairs.  In live
mode, specs can be overridden with data from the exchange REST API.

Usage:
    provider = InstrumentProvider()
    provider.add(instrument)           # manual registration
    inst = provider.get("BTC-USDT")    # raises KeyError if not found
    qty = provider.align_quantity("BTC-USDT", Decimal("0.12345"))
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Optional

from ztrade.core.entities.instrument import Instrument

logger = logging.getLogger(__name__)

# Default specs for common instruments (can be overridden at runtime)
_DEFAULTS: dict[str, Instrument] = {
    "BTC-USDT": Instrument(
        instrument_id="BTC-USDT",
        tick_size=Decimal("0.1"),
        lot_size=Decimal("0.001"),
        contract_size=Decimal("0.01"),
        max_leverage=125,
    ),
    "BTCUSDT": Instrument(
        instrument_id="BTCUSDT",
        tick_size=Decimal("0.1"),
        lot_size=Decimal("0.001"),
        contract_size=Decimal("0.01"),
        max_leverage=125,
    ),
    "ETH-USDT": Instrument(
        instrument_id="ETH-USDT",
        tick_size=Decimal("0.01"),
        lot_size=Decimal("0.01"),
        contract_size=Decimal("0.1"),
        max_leverage=100,
    ),
    "ETHUSDT": Instrument(
        instrument_id="ETHUSDT",
        tick_size=Decimal("0.01"),
        lot_size=Decimal("0.01"),
        contract_size=Decimal("0.1"),
        max_leverage=100,
    ),
}


class InstrumentProvider:
    """In-memory instrument specification provider.

    Pre-populated with defaults for common instruments.  Additional
    instruments can be added via ``add()`` or ``load_from_exchange()``.
    """

    def __init__(self) -> None:
        self._instruments: dict[str, Instrument] = dict(_DEFAULTS)

    def add(self, instrument: Instrument) -> None:
        """Register or overwrite an instrument spec."""
        self._instruments[instrument.instrument_id] = instrument
        logger.debug("Registered instrument: %s", instrument.instrument_id)

    def get(self, instrument_id: str) -> Instrument:
        """Get instrument spec.  Raises KeyError if not found."""
        inst = self._instruments.get(instrument_id)
        if inst is None:
            raise KeyError(f"Instrument {instrument_id!r} not found in provider")
        return inst

    def has(self, instrument_id: str) -> bool:
        return instrument_id in self._instruments

    def align_quantity(self, instrument_id: str, qty: Decimal) -> Decimal:
        """Align quantity to lot_size for the given instrument."""
        return self.get(instrument_id).align_quantity(qty)

    def align_price(self, instrument_id: str, price: Decimal) -> Decimal:
        """Align price to tick_size for the given instrument."""
        return self.get(instrument_id).align_price(price)

    @property
    def instruments(self) -> list[str]:
        return list(self._instruments.keys())

    def load_from_exchange(self, exchange_data: list[dict]) -> None:
        """Load instrument specs from exchange API response.

        Expected format per entry:
            {"instrument_id": "BTC-USDT", "tick_size": "0.1",
             "lot_size": "0.001", "contract_size": "0.01", "max_leverage": 125}
        """
        for entry in exchange_data:
            inst = Instrument(
                instrument_id=entry["instrument_id"],
                tick_size=Decimal(str(entry["tick_size"])),
                lot_size=Decimal(str(entry["lot_size"])),
                contract_size=Decimal(str(entry.get("contract_size", "1"))),
                max_leverage=int(entry.get("max_leverage", 20)),
            )
            self.add(inst)
        logger.info("Loaded %d instruments from exchange data", len(exchange_data))
