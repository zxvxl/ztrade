"""Audit logger — append-only JSONL trail of all AI decisions.

File location: logs/ai_audit.jsonl (configurable)
Format: one JSON object per line, each with ts_iso, event_type, data.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any


class AuditLogger:
    """Thread-safe append-only JSONL audit logger."""

    def __init__(self, path: str = "logs/ai_audit.jsonl") -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._buffer: list[str] = []

    # ---- Public API -------------------------------------------------------

    def log(self, event_type: str, data: dict[str, Any]) -> None:
        """Append one audit record (buffered, flushed on flush() or close)."""
        record = {
            "ts": int(time.time() * 1000),
            "ts_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "event_type": event_type,
            "data": data,
        }
        with self._lock:
            self._buffer.append(json.dumps(record, default=str))
        # Auto-flush when buffer reaches 10 entries
        if len(self._buffer) >= 10:
            self.flush()

    def flush(self) -> None:
        """Write buffered records to disk."""
        with self._lock:
            if not self._buffer:
                return
            lines = self._buffer[:]
            self._buffer.clear()

        with open(self._path, "a", encoding="utf-8") as f:
            for line in lines:
                f.write(line + "\n")

    def close(self) -> None:
        """Flush remaining records and close."""
        self.flush()

    def recent(self, n: int = 50) -> list[dict]:
        """Return the last n audit records (reads from disk)."""
        try:
            with open(self._path, encoding="utf-8") as f:
                lines = f.readlines()
            records = []
            for line in reversed(lines[-n:]):
                line = line.strip()
                if line:
                    try:
                        records.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass
            return list(reversed(records))
        except FileNotFoundError:
            return []
