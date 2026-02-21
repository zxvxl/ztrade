"""Z-Trade infrastructure components.

Provides concrete implementations of core interfaces:
- MessageBus: intra-process event routing (Live + Backtest)
- Cache: L1 local + L2 Redis two-level cache
- StateManager: cross-process state sync via Redis
- Clock: time abstraction (System + Simulated)
"""
