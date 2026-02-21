"""System event definitions.

Ref: ADR-018
"""

from dataclasses import dataclass
from enum import Enum


class AlertLevel(str, Enum):
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


@dataclass(frozen=True)
class AlertEvent:
    """System alert event."""

    alert_id: str
    level: AlertLevel
    exchange: str
    message: str
    ts_event: int


@dataclass(frozen=True)
class SystemReadyEvent:
    """Emitted when the trading node is fully initialized."""

    exchange: str
    ts_event: int


@dataclass(frozen=True)
class SystemHaltedEvent:
    """Emitted when the trading node is halted."""

    exchange: str
    reason: str
    ts_event: int
