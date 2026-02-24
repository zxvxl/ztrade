"""OrderReconciler — detect and fix state drift between local cache and exchange.

Reference: ADR-021 (Order Reconciliation)

Responsibilities:
- Periodic polling of exchange open orders
- Compare with local Cache order state
- Emit correction events for discrepancies:
    * LOCAL_ONLY  → emit OrderCanceled (local stale order)
    * REMOTE_ONLY → log alert (missed order, requires manual review)
    * STATE_MISMATCH → update local state to match exchange

Usage:
    reconciler = OrderReconciler(executor, cache, bus)
    reconciler.reconcile()  # call periodically (e.g., every 60s)
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Any, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from ztrade.execution.executor import IExecutor
    from ztrade.infra.cache import Cache
    from ztrade.core.interfaces import IMessageBus

logger = logging.getLogger(__name__)


class DiscrepancyType(str, Enum):
    LOCAL_ONLY = "LOCAL_ONLY"      # Local has order, exchange doesn't
    REMOTE_ONLY = "REMOTE_ONLY"    # Exchange has order, local doesn't
    STATE_MISMATCH = "STATE_MISMATCH"  # Both have order but state differs


@dataclass(frozen=True)
class Discrepancy:
    """A single order state discrepancy."""
    type: DiscrepancyType
    client_order_id: str
    local_state: Optional[str] = None
    remote_state: Optional[str] = None
    details: Optional[dict] = None


class OrderReconciler:
    """Reconciles local order state with exchange.

    Args:
        executor: IExecutor that can query exchange order state
        cache: Local Cache instance
        bus: MessageBus for publishing correction events
        exchange: Exchange identifier for logging
    """

    def __init__(
        self,
        executor: "IExecutor",
        cache: "Cache",
        bus: "IMessageBus",
        exchange: str = "",
    ) -> None:
        self._executor = executor
        self._cache = cache
        self._bus = bus
        self._exchange = exchange
        self._discrepancy_count = 0

    def reconcile(self) -> list[Discrepancy]:
        """Run reconciliation cycle.

        Returns:
            List of discrepancies found and (attempted to be) resolved.
        """
        discrepancies: list[Discrepancy] = []

        try:
            # Fetch open orders from exchange
            remote_orders = self._fetch_remote_orders()
            local_orders = self._cache.get_all_orders()

            # Build lookup by client_order_id
            remote_by_coid: dict[str, dict] = {
                o.get("client_order_id", o.get("order_id", "")): o
                for o in remote_orders
                if o.get("client_order_id") or o.get("order_id")
            }

            # Check local orders against remote
            for coid, local_order in local_orders.items():
                remote_order = remote_by_coid.get(coid)

                if remote_order is None:
                    # Local-only: order was canceled on exchange but we don't know
                    if self._is_active_local(local_order):
                        disc = Discrepancy(
                            type=DiscrepancyType.LOCAL_ONLY,
                            client_order_id=coid,
                            local_state=str(getattr(local_order, "status", "unknown")),
                        )
                        discrepancies.append(disc)
                        self._handle_local_only(coid, local_order)
                else:
                    # Both exist: check for state mismatch
                    if self._state_mismatch(local_order, remote_order):
                        disc = Discrepancy(
                            type=DiscrepancyType.STATE_MISMATCH,
                            client_order_id=coid,
                            local_state=str(getattr(local_order, "status", "unknown")),
                            remote_state=remote_order.get("status", "unknown"),
                        )
                        discrepancies.append(disc)
                        self._handle_state_mismatch(coid, local_order, remote_order)

            # Check for remote-only orders
            local_coids = set(local_orders.keys())
            remote_coids = set(remote_by_coid.keys())
            for coid in remote_coids - local_coids:
                remote_order = remote_by_coid[coid]
                disc = Discrepancy(
                    type=DiscrepancyType.REMOTE_ONLY,
                    client_order_id=coid,
                    remote_state=remote_order.get("status", "unknown"),
                    details={"remote": remote_order},
                )
                discrepancies.append(disc)
                self._handle_remote_only(coid, remote_order)

            if discrepancies:
                self._discrepancy_count += len(discrepancies)
                logger.warning(
                    "Reconciliation found %d discrepancies (total=%d)",
                    len(discrepancies), self._discrepancy_count
                )

        except Exception:
            logger.error("Reconciliation failed", exc_info=True)

        return discrepancies

    def _fetch_remote_orders(self) -> list[dict]:
        """Fetch open orders from exchange via executor."""
        try:
            if hasattr(self._executor, 'get_open_orders'):
                return self._executor.get_open_orders() or []
            # Fallback: try query_all_orders for exchanges that don't support open orders
            if hasattr(self._executor, 'query_all_orders'):
                return self._executor.query_all_orders() or []
        except Exception as exc:
            logger.warning("Failed to fetch remote orders: %s", exc)
        return []

    def _is_active_local(self, order: Any) -> bool:
        """Check if local order is in an active state."""
        from ztrade.core.entities.order import OrderStatus
        status = getattr(order, 'status', None)
        if status is None:
            return False
        if isinstance(status, OrderStatus):
            return status in (OrderStatus.SUBMITTED, OrderStatus.ACCEPTED, OrderStatus.PARTIALLY_FILLED)
        return str(status).upper() in ("SUBMITTED", "ACCEPTED", "PARTIALLY_FILLED")

    def _state_mismatch(self, local: Any, remote: dict) -> bool:
        """Check if local and remote order states differ meaningfully."""
        local_status = str(getattr(local, 'status', '')).upper()
        remote_status = str(remote.get('status', '')).upper()

        # Map common status differences that are not real mismatches
        status_equivalents = {
            'SUBMITTED': {'SUBMITTED', 'PENDING', 'NEW'},
            'ACCEPTED': {'ACCEPTED', 'PARTIALLY_FILLED', 'FILLED'},
            'FILLED': {'FILLED', 'CLOSED'},
        }

        if local_status == remote_status:
            return False

        local_equiv = status_equivalents.get(local_status, {local_status})
        return remote_status not in local_equiv

    def _handle_local_only(self, coid: str, local_order: Any) -> None:
        """Handle case where local has order but exchange doesn't."""
        logger.warning(
            "LOCAL_ONLY: Order %s not found on exchange, emitting cancel",
            coid
        )
        # Emit OrderCanceled to sync state
        try:
            from ztrade.core.events.order import OrderCanceled
            from ztrade.core.interfaces import IClock
            import uuid

            canceled = OrderCanceled(
                event_id=str(uuid.uuid4()),
                client_order_id=coid,
                instrument_id=getattr(local_order, 'instrument_id', ''),
                strategy_id=getattr(local_order, 'strategy_id', ''),
                ts_event=int(time.time() * 1000),
                ts_init=int(time.time() * 1000),
            )
            self._bus.publish(f"events.order.{getattr(local_order, 'strategy_id', 'unknown')}", canceled)
        except Exception as exc:
            logger.error("Failed to emit cancel for LOCAL_ONLY order %s: %s", coid, exc)

    def _handle_remote_only(self, coid: str, remote_order: dict) -> None:
        """Handle case where exchange has order but local doesn't."""
        logger.error(
            "REMOTE_ONLY: Order %s found on exchange but not in local cache "
            "(requires manual review): %s",
            coid, remote_order
        )
        # Publish alert for monitoring
        try:
            from ztrade.core.events.system import AlertEvent, AlertLevel
            import uuid

            alert = AlertEvent(
                alert_id=str(uuid.uuid4()),
                level=AlertLevel.WARNING,
                exchange=self._exchange,
                message=f"Remote-only order detected: {coid}",
                ts_event=int(time.time() * 1000),
            )
            self._bus.publish("events.alert", alert)
        except Exception as exc:
            logger.error("Failed to publish alert for REMOTE_ONLY order %s: %s", coid, exc)

    def _handle_state_mismatch(self, coid: str, local: Any, remote: dict) -> None:
        """Handle case where order states differ."""
        local_status = str(getattr(local, 'status', 'unknown'))
        remote_status = remote.get('status', 'unknown')

        logger.warning(
            "STATE_MISMATCH: Order %s local=%s remote=%s, syncing to remote",
            coid, local_status, remote_status
        )

        # Update local cache to match exchange
        try:
            # Create a copy with updated status
            updated = self._cache.get_order(coid)
            if updated is not None:
                # Force update status field
                object.__setattr__(updated, '_status', remote_status)
                self._cache.update_order(coid, updated)
        except Exception as exc:
            logger.error("Failed to update local order %s state: %s", coid, exc)

    @property
    def discrepancy_count(self) -> int:
        """Total discrepancies found since initialization."""
        return self._discrepancy_count


import time  # for _handle_local_only
