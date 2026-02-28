"""JSONL audit logger for command execution traceability.

Append-only JSONL file writer for audit trail. Each line is a self-contained
JSON record with timestamp, actor, action, payload, and result.

File path: data/audit_logs/audit_{node_id}.jsonl

Rotation policy:
- Daily rotation at midnight UTC
- Max file size: 100MB
- Retention: 30 days
"""

from __future__ import annotations

import gzip
import json
import logging
import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Rotation constants
_MAX_FILE_SIZE_BYTES = 100 * 1024 * 1024  # 100MB
_RETENTION_DAYS = 30
_ROTATION_CHECK_INTERVAL_S = 60  # Check rotation every 60 seconds


class AuditLogger:
    """Append-only JSONL file writer for audit trail with rotation support.

    Usage:
        audit = AuditLogger(log_dir="data/audit_logs", node_id="binance_live")
        audit.log(action="CLOSE_POSITION", actor="user",
                  payload={"instrument_id": "BTCUSDT"}, result="ok")

    Rotation:
        - Daily rotation at midnight UTC
        - Max file size: 100MB
        - Old logs compressed to .gz
        - Retention: 30 days
    """

    def __init__(
        self,
        log_dir: str = "data/audit_logs",
        node_id: str = "unknown",
        max_file_size: int = _MAX_FILE_SIZE_BYTES,
        retention_days: int = _RETENTION_DAYS,
    ) -> None:
        self._node_id = node_id
        self._log_dir = Path(log_dir)
        self._log_dir.mkdir(parents=True, exist_ok=True)
        self._file_path = self._log_dir / f"audit_{node_id}.jsonl"
        self._max_file_size = max_file_size
        self._retention_days = retention_days
        self._last_rotation_check = 0
        self._current_date = datetime.now(timezone.utc).strftime("%Y%m%d")

    @property
    def file_path(self) -> Path:
        return self._file_path

    def _should_rotate(self) -> bool:
        """Check if log rotation is needed (daily or size limit)."""
        current_date = datetime.now(timezone.utc).strftime("%Y%m%d")
        if current_date != self._current_date:
            return True
        if self._file_path.exists():
            return self._file_path.stat().st_size >= self._max_file_size
        return False

    def _rotate(self) -> None:
        """Perform log rotation: archive current file and clean old logs."""
        if not self._file_path.exists():
            return

        # Generate archive filename with timestamp
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        archive_name = f"audit_{self._node_id}_{timestamp}.jsonl.gz"
        archive_path = self._log_dir / archive_name

        try:
            # Compress current log to .gz
            with open(self._file_path, "rb") as f_in:
                with gzip.open(archive_path, "wb") as f_out:
                    shutil.copyfileobj(f_in, f_out)

            # Clear current log file
            self._file_path.write_text("")
            self._current_date = datetime.now(timezone.utc).strftime("%Y%m%d")

            logger.info("Audit log rotated: %s -> %s", self._file_path.name, archive_name)

            # Clean old archives
            self._cleanup_old_logs()

        except Exception:
            logger.warning("Audit log rotation failed", exc_info=True)

    def _cleanup_old_logs(self) -> None:
        """Remove archived logs older than retention_days."""
        cutoff_time = time.time() - (self._retention_days * 24 * 3600)

        try:
            for file_path in self._log_dir.glob("*.gz"):
                if file_path.stat().st_mtime < cutoff_time:
                    file_path.unlink()
                    logger.debug("Removed old audit log: %s", file_path.name)
        except Exception:
            logger.warning("Audit log cleanup failed", exc_info=True)

    def _check_rotation(self) -> None:
        """Check and perform rotation if needed (throttled)."""
        now = time.time()
        if now - self._last_rotation_check < _ROTATION_CHECK_INTERVAL_S:
            return
        self._last_rotation_check = now

        if self._should_rotate():
            self._rotate()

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
        # Check rotation before writing
        self._check_rotation()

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

    def read_recent(self, limit: int = 100, include_archives: bool = False) -> list[dict]:
        """Read last N audit entries (for WebAPI).

        Reads from the tail of the current file. Returns entries in chronological order
        (oldest first within the returned window).

        Args:
            limit: Maximum number of entries to return
            include_archives: If True, also search archived logs (slower)
        """
        entries = []

        # Read from current log file
        if self._file_path.exists():
            try:
                with open(self._file_path, "r", encoding="utf-8") as f:
                    lines = f.readlines()
                for line in lines:
                    line = line.strip()
                    if line:
                        try:
                            entries.append(json.loads(line))
                        except json.JSONDecodeError:
                            continue
            except Exception:
                logger.warning("Audit read failed", exc_info=True)

        # If we need more entries and include_archives is True, read from archives
        if include_archives and len(entries) < limit:
            try:
                # Get list of archive files sorted by modification time (newest first)
                archives = sorted(
                    self._log_dir.glob("*.jsonl.gz"),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True
                )

                for archive in archives:
                    if len(entries) >= limit:
                        break
                    try:
                        with gzip.open(archive, "rt", encoding="utf-8") as f:
                            archive_lines = f.readlines()
                        for line in archive_lines:
                            line = line.strip()
                            if line:
                                try:
                                    entries.append(json.loads(line))
                                except json.JSONDecodeError:
                                    continue
                            if len(entries) >= limit:
                                break
                    except Exception:
                        continue
            except Exception:
                logger.warning("Archive read failed", exc_info=True)

        # Return last N entries in chronological order
        entries = entries[-limit:] if len(entries) > limit else entries
        return entries
