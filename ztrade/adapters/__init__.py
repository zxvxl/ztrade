"""Exchange adapter registry — auto-discovers and registers all available adapters."""
from ztrade.adapters.registry import get_registry, AdapterRegistry

__all__ = ["get_registry", "AdapterRegistry"]
