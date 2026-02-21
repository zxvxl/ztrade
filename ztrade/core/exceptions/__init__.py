"""Z-Trade exception hierarchy."""


class ZTradeError(Exception):
    """Base exception for all Z-Trade errors."""


class RetryableError(ZTradeError):
    """Error that can be retried (e.g., network timeout, rate limit)."""


class NonRetryableError(ZTradeError):
    """Error that should not be retried (e.g., invalid parameters)."""


class FatalError(ZTradeError):
    """Fatal error requiring system shutdown (e.g., data corruption)."""


class InvalidStateTransition(ZTradeError):
    """Raised when an invalid order state transition is attempted."""

    def __init__(self, current_status: str, event_type: str) -> None:
        self.current_status = current_status
        self.event_type = event_type
        super().__init__(
            f"Invalid state transition: {current_status} + {event_type}"
        )
