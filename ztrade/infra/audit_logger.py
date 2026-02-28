"""JSONL audit logger for command execution traceability.

Append-only JSONL file writer for audit trail. Each line is a self-contained
JSON record with timestamp, actor, action, payload, and result.

File path: data/audit_logs/audit_{node_id}.jsonl
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class AuditLogger:
    """Append-only JSONL file writer for audit trail.

    Usage:
        audit = AuditLogger(log_dir="data/audit_logs", node_id="binance_live")
        audit.log(action="CLOSE_POSITION", actor="user",
                  payload={"instrument_id": "BTCUSDT"}, result="ok")
    """

    def __init__(self, log_dir: str = "data/audit_logs", node_id: str = "unknown") -> None:
        self._node_id = node_id
        self._log_dir = Path(log_dir)
        self._log_dir.mkdir(parents=True, exist_ok=True)
        self._file_path = self._log_dir / f"audit_{node_id}.jsonl"

    @property
    def file_path(self) -> Path:
        return self._file_path

    def log(
        self,
        action: str,
        actor: str = "system",
        payload: dict[str, Any] | None = None,
        result: str = "ok",
        reason: str = "",
        request_id: str = "",
    ) -> None:
        """Write one audit entry as a JSONL line."""
        entry = {
            "ts": int(time.time() * 1000),
            "ts_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "node_id": self._node_id,
            "action": action,
            "actor": actor,
            "payload": payload or {},
            "result": result,
            "reason": reason,
            "request_id": request_id,
        }
        try:
            with open(self._file_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, default=str) + "\n")
        except Exception:
            logger.warning("Audit write failed", exc_info=True)

    def read_recent(self, limit: int = 100) -> list[dict]:
        """Read last N audit entries (for WebAPI).

        Reads from the tail of the file. Returns entries in chronological order
        (oldest first within the returned window).
        """
        if not self._file_path.exists():
            return []
        try:
            with open(self._file_path, "r", encoding="utf-8") as f:
                lines = f.readlines()
            tail = lines[-limit:] if len(lines) > limit else lines
            result = []
            for line in tail:
                line = line.strip()
                if line:
                    try:
                        result.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
            return result
        except Exception:
            logger.warning("Audit read failed", exc_info=True)
            return []
