"""ztrade/core/constants.py

全局常量定义。运行时不可变。
"""

# ── Node ─────────────────────────────────────────────────────
HEARTBEAT_INTERVAL_S: int = 10
HEARTBEAT_TTL_S: int = 60
SHUTDOWN_TIMEOUT_S: int = 45

# ── Redis ────────────────────────────────────────────────────
BLPOP_TIMEOUT_S: int = 1

# ── Cache ────────────────────────────────────────────────────
MAX_CANDLE_BARS: int = 500
ORDER_TERMINAL_TTL_S: int = 86400   # 24h

TERMINAL_ORDER_STATUSES: frozenset[str] = frozenset({
    "FILLED", "CANCELED", "EXPIRED", "REJECTED", "DENIED",
})

# ── Risk ─────────────────────────────────────────────────────
R1_AUTO_RECOVERY_RATIO: float = 0.7   # HALTED 恢复阈值 = R1_limit * 0.7
R7_MAX_LEVERAGE: int = 10             # v1 硬编码

# ── WebSocket ────────────────────────────────────────────────
WS_SNAPSHOT_INTERVAL_S: float = 2.0

# ── DecisionStore ────────────────────────────────────────────
SQLITE_BUSY_TIMEOUT_MS: int = 5000

# ── Audit ────────────────────────────────────────────────────
AUDIT_LOG_DIR: str = "data/audit_logs"
