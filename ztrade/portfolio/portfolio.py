"""Portfolio — position management and PnL tracking.

Reference: SYSTEM_ARCHITECTURE_v7.md §7.5 (Portfolio)

Responsibilities:
- Maintain open positions (keyed by instrument_id + strategy_id).
- Update positions on every OrderFilled event.
- Calculate realized and unrealized PnL.
- Publish PositionEvent (Opened / Changed / Closed) to MessageBus.
- Sync position state to Cache.

Subscriptions: events.order.{strategy_id}  (wildcard: events.order.*)
Publishes:     events.position.{strategy_id}

Single-writer: only Portfolio writes to the positions domain in Cache.
"""

from __future__ import annotations

import logging
import uuid
from decimal import Decimal
from typing import Optional

from ztrade.core.entities.position import Position
from ztrade.core.events.order import OrderFilled
from ztrade.core.events.position import PositionChanged, PositionClosed, PositionOpened
from ztrade.core.interfaces import IClock, IMessageBus
from ztrade.infra.cache import Cache

logger = logging.getLogger(__name__)


class Portfolio:
    """Manages live position state and PnL computation.

    One Portfolio instance per TradingNode (per exchange process).

    Usage:
        portfolio = Portfolio(clock=clock, bus=bus, cache=cache)
        # Portfolio auto-subscribes to order events and maintains positions.
        balance = Decimal("10000")
        portfolio.set_balance(balance)
    """

    def __init__(self, clock: IClock, bus: IMessageBus, cache: Cache) -> None:
        self._clock = clock
        self._bus = bus
        self._cache = cache

        # Track closed positions for trade records / auditing
        self._closed_positions: list[Position] = []

        # Subscribe to all order events
        self._bus.subscribe("events.order.*", self._on_order_event)
        logger.info("Portfolio initialized")

    # ---- Public API -------------------------------------------------------

    def set_balance(self, balance: Decimal) -> None:
        """Update account balance in cache (called from account update handler)."""
        self._cache.update_account({"balance": str(balance)})

    def get_position(self, strategy_id: str, instrument_id: str) -> Optional[Position]:
        key = self._position_key(strategy_id, instrument_id)
        pos = self._cache.get_position(key)
        if pos is not None and pos.is_closed:
            return None
        return pos

    def get_all_positions(self) -> dict[str, Position]:
        return {k: v for k, v in self._cache.get_all_positions().items()
                if isinstance(v, Position) and not v.is_closed}

    def get_closed_positions(self) -> list[Position]:
        """Return all positions that have been closed during this session."""
        return list(self._closed_positions)

    def get_unrealized_pnl(self, strategy_id: str, instrument_id: str) -> Decimal:
        """Calculate unrealized PnL for a position using latest candle close."""
        pos = self.get_position(strategy_id, instrument_id)
        if pos is None or pos.is_closed:
            return Decimal(0)
        candles = self._cache.get_candles(instrument_id, "1m", n=1)
        if not candles:
            logger.warning("No candles for %s:1m, unrealized PnL unavailable", instrument_id)
            return Decimal(0)
        return pos.calc_unrealized_pnl(candles[-1].close)

    def get_total_unrealized_pnl(self) -> Decimal:
        total = Decimal(0)
        for key, pos in self._cache.get_all_positions().items():
            if isinstance(pos, Position) and not pos.is_closed:
                strategy_id, instrument_id = key.split(":", 1)
                total += self.get_unrealized_pnl(strategy_id, instrument_id)
        return total

    # ---- Event handlers ---------------------------------------------------

    def _on_order_event(self, event) -> None:
        """Route order events; only OrderFilled updates positions."""
        if isinstance(event, OrderFilled):
            self._handle_fill(event)

    def _handle_fill(self, fill: OrderFilled) -> None:
        """Apply a fill to the relevant position."""
        key = self._position_key(fill.strategy_id, fill.instrument_id)
        ts = self._clock.timestamp_ms()

        existing = self._cache.get_position(key)

        if existing is None or existing.is_closed:
            # New position opened
            pos = Position(fill.instrument_id, fill.strategy_id, fill, signal_id=getattr(fill, 'signal_id', None))
            self._cache.add_position(key, pos)
            self._update_daily_pnl(fill.instrument_id, fill.commission * -1)

            event = PositionOpened(
                event_id=str(uuid.uuid4()),
                position_id=pos.position_id,
                instrument_id=fill.instrument_id,
                strategy_id=fill.strategy_id,
                ts_event=ts,
                ts_init=ts,
                side=pos.side.value,
                quantity=pos.quantity,
                avg_entry_price=pos.avg_entry_price,
                opening_fill=fill,
            )
            self._bus.publish(f"events.position.{fill.strategy_id}", event)
            self._recalculate_used_margin()
            logger.info(
                "Position opened: %s %s qty=%s @%s",
                pos.side.value, fill.instrument_id,
                pos.quantity, pos.avg_entry_price,
            )

        else:
            prev_qty = existing.quantity
            existing.apply(fill)

            if existing.is_closed:
                # Realized PnL from the close
                self._update_daily_pnl(fill.instrument_id, existing.realized_pnl)
                self._cache.update_position(key, existing)

                event = PositionClosed(
                    event_id=str(uuid.uuid4()),
                    position_id=existing.position_id,
                    instrument_id=fill.instrument_id,
                    strategy_id=fill.strategy_id,
                    ts_event=ts,
                    ts_init=ts,
                    realized_pnl=existing.realized_pnl,
                    closing_fill=fill,
                )
                self._bus.publish(f"events.position.{fill.strategy_id}", event)
                # Remove from active positions but keep in closed list
                self._closed_positions.append(existing)
                self._cache.remove_position(key)
                self._recalculate_used_margin()
                logger.info(
                    "Position closed: %s realized_pnl=%s",
                    fill.instrument_id, existing.realized_pnl,
                )

            else:
                self._cache.update_position(key, existing)
                event = PositionChanged(
                    event_id=str(uuid.uuid4()),
                    position_id=existing.position_id,
                    instrument_id=fill.instrument_id,
                    strategy_id=fill.strategy_id,
                    ts_event=ts,
                    ts_init=ts,
                    side=existing.side.value,
                    quantity=existing.quantity,
                    avg_entry_price=existing.avg_entry_price,
                    trigger_fill=fill,
                )
                self._bus.publish(f"events.position.{fill.strategy_id}", event)
                self._recalculate_used_margin()
                logger.debug(
                    "Position changed: %s qty %s→%s",
                    fill.instrument_id, prev_qty, existing.quantity,
                )

    def _update_daily_pnl(self, instrument_id: str, pnl: Decimal) -> None:
        current = self._cache.get_symbol_daily_pnl(instrument_id)
        self._cache.update_symbol_daily_pnl(instrument_id, current + pnl)

    def _recalculate_used_margin(self) -> None:
        """Recompute used_margin as sum of open position notional values.

        For spot/paper mode: margin = quantity × avg_entry_price (1× leverage).
        This keeps R5 (margin utilisation rule) accurate after every fill.
        """
        total = sum(
            pos.quantity * pos.avg_entry_price
            for pos in self._cache.get_all_positions().values()
            if isinstance(pos, Position) and not pos.is_closed
        )
        self._cache.update_account({"used_margin": str(total)})

    @staticmethod
    def _position_key(strategy_id: str, instrument_id: str) -> str:
        return f"{strategy_id}:{instrument_id}"
