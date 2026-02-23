"""EventStore — append-only SQLite event log for persistence and auditing.

Reference: SYSTEM_ARCHITECTURE_v7.md §8 (EventStore)

Sidecar persistence: engines append events AFTER processing.
Write failures do NOT affect the main event pipeline.

Usage:
    store = EventStore(db_path="data/events.db")
    store.append("events.order.strat1", order_filled_event)
    events = store.replay("OrderFilled", since_ms=1700000000000)
    store.close()
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from dataclasses import asdict, is_dataclass
from decimal import Decimal
from typing import Any, Optional

logger = logging.getLogger(__name__)


class _DecimalEncoder(json.JSONEncoder):
    """JSON encoder that serializes Decimal as string."""

    def default(self, o: Any) -> Any:
        if isinstance(o, Decimal):
            return str(o)
        return super().default(o)


class EventStore:
    """SQLite append-only event log.

    All writes are idempotent by event_id (INSERT OR IGNORE).
    Read operations are available for crash recovery and auditing.
    """

    def __init__(self, db_path: str = "data/events.db") -> None:
        self._db_path = db_path
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type TEXT NOT NULL,
                event_id TEXT UNIQUE NOT NULL,
                topic TEXT NOT NULL,
                payload TEXT NOT NULL,
                ts_event INTEGER NOT NULL,
                ts_stored INTEGER NOT NULL
            )
        """)
        self._conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_events_type_ts
            ON events (event_type, ts_event)
        """)
        self._conn.commit()
        logger.info("EventStore initialized at %s", db_path)

    def append(self, topic: str, event: Any) -> None:
        """Append event to the store (idempotent by event_id).

        Write failures are logged but do NOT propagate exceptions,
        keeping the main event pipeline unaffected.
        """
        try:
            event_type = type(event).__name__
            event_id = getattr(event, "event_id", None)
            if event_id is None:
                logger.warning(
                    "Event %s has no event_id, skipping EventStore append",
                    event_type,
                )
                return

            ts_event = getattr(event, "ts_event", 0)
            ts_stored = int(time.time() * 1000)

            # Serialize to JSON
            if is_dataclass(event) and not isinstance(event, type):
                payload = json.dumps(asdict(event), cls=_DecimalEncoder)
            elif hasattr(event, "__dict__"):
                payload = json.dumps(
                    {k: v for k, v in event.__dict__.items() if not k.startswith("_")},
                    cls=_DecimalEncoder,
                )
            else:
                payload = json.dumps({"value": str(event)})

            self._conn.execute(
                """INSERT OR IGNORE INTO events
                   (event_type, event_id, topic, payload, ts_event, ts_stored)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (event_type, event_id, topic, payload, ts_event, ts_stored),
            )
            self._conn.commit()
        except Exception:
            logger.warning(
                "EventStore: failed to append %s",
                type(event).__name__,
                exc_info=True,
            )

    def replay(
        self,
        event_type: str,
        since_ms: int = 0,
        limit: int = 10000,
    ) -> list[dict]:
        """Replay events of a given type since a timestamp.

        Returns list of dicts with keys: event_type, event_id, topic,
        payload (parsed JSON), ts_event, ts_stored.
        """
        cursor = self._conn.execute(
            """SELECT event_type, event_id, topic, payload, ts_event, ts_stored
               FROM events
               WHERE event_type = ? AND ts_event >= ?
               ORDER BY ts_event ASC
               LIMIT ?""",
            (event_type, since_ms, limit),
        )
        results = []
        for row in cursor:
            results.append({
                "event_type": row[0],
                "event_id": row[1],
                "topic": row[2],
                "payload": json.loads(row[3]),
                "ts_event": row[4],
                "ts_stored": row[5],
            })
        return results

    def count(self, event_type: Optional[str] = None) -> int:
        """Count events, optionally filtered by type."""
        if event_type:
            cursor = self._conn.execute(
                "SELECT COUNT(*) FROM events WHERE event_type = ?",
                (event_type,),
            )
        else:
            cursor = self._conn.execute("SELECT COUNT(*) FROM events")
        return cursor.fetchone()[0]

    def close(self) -> None:
        """Close the database connection."""
        self._conn.close()
        logger.info("EventStore closed")
