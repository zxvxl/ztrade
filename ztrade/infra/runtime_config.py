"""RuntimeConfig — 运行时参数热更新（进程内存 + 可选 Redis 持久化）。

运行时可调整的风控参数（无需重启进程）：
  max_daily_loss_pct    — R1 日最大亏损 %（默认 5.0）
  single_risk_pct       — R2 单笔最大风险 %（默认 2.0）
  max_symbol_position_pct — R3 单标的最大仓位 %（默认 20.0）
  symbol_daily_loss_pct — R4 单标的日最大亏损 %（默认 2.0）
  max_margin_utilization — R5 最大保证金利用率 %（默认 80.0）
  same_dir_exposure_pct — R6 同向持仓最大暴露 %（默认 30.0）

用法：
    rt = RuntimeConfig(redis_client=redis, node_id="binance_live")
    rt.set("max_daily_loss_pct", 3.0)   # 立即生效（无需重启）
    v = rt.get("max_daily_loss_pct")    # 3.0
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from ztrade.infra.cache import CacheKey

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 默认值（与 RiskEngine 规则当前硬编码值保持一致）
# ---------------------------------------------------------------------------

DEFAULTS: dict[str, float | int] = {
    "max_daily_loss_pct": 5.0,          # R1: 日最大亏损 %（default 5%）
    "single_risk_pct": 2.0,             # R2: 单笔风险 %（default 2%）
    "max_symbol_position_pct": 30.0,    # R3: 单品种仓位上限 %（default 30%）
    "symbol_daily_loss_pct": 3.0,       # R4: 单品种日亏损 %（default 3%）
    "max_margin_utilization": 80.0,     # R5: 保证金利用率上限 %（default 80%）
    "same_dir_exposure_pct": 50.0,      # R6: 同向暴露上限 %（default 50%）
}

# Valid ranges for runtime parameters (min_exclusive, max_inclusive)
PARAM_LIMITS: dict[str, tuple[float, float]] = {
    "max_daily_loss_pct":       (0.0, 50.0),
    "single_risk_pct":          (0.0, 20.0),
    "max_symbol_position_pct":  (0.0, 100.0),
    "symbol_daily_loss_pct":    (0.0, 30.0),
    "max_margin_utilization":   (0.0, 100.0),
    "same_dir_exposure_pct":    (0.0, 100.0),
}


def _validate_param(key: str, value: float) -> None:
    """Raise ValueError if value is outside allowed range."""
    if key not in PARAM_LIMITS:
        return  # Unknown params pass through
    lo, hi = PARAM_LIMITS[key]
    if not (lo < value <= hi):
        raise ValueError(
            f"Parameter '{key}' value {value} is out of range ({lo}, {hi}]"
        )


class RuntimeConfig:
    """线程安全的运行时参数存储。

    无 Redis 时：参数仅存于进程内存，重启后恢复默认值。
    有 Redis 时：set() 同步写入 Redis Hash，重启后自动恢复。
    """

    def __init__(
        self,
        redis_client: Any = None,
        node_id: str = "default_paper",
        *,
        exchange: str | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._store: dict[str, Any] = dict(DEFAULTS)
        self._redis = redis_client

        # Support legacy exchange= kwarg for backward compat
        if exchange is not None and node_id == "default_paper":
            node_id = exchange

        self._node_id = node_id
        self._redis_key = CacheKey.config_risk(node_id)

        if self._redis is not None:
            self._migrate_and_load()

    # ---- Public API -------------------------------------------------------

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._store.get(key, default)

    def set(self, key: str, value: Any) -> None:
        _validate_param(key, float(value))
        with self._lock:
            self._store[key] = value
            if self._redis is not None:
                try:
                    self._redis.hset(self._redis_key, key, str(value))
                except Exception:
                    pass  # Redis write failure is non-fatal

    def update(self, params: dict[str, Any]) -> None:
        """Batch update multiple parameters."""
        # Validate all params before updating any
        for key, value in params.items():
            _validate_param(key, float(value))
        for key, value in params.items():
            self.set(key, value)

    def get_all(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._store)

    def reset_to_defaults(self) -> None:
        with self._lock:
            self._store = dict(DEFAULTS)
            if self._redis is not None:
                try:
                    self._redis.delete(self._redis_key)
                except Exception:
                    pass

    # ---- Internal ---------------------------------------------------------

    def _migrate_and_load(self) -> None:
        """加载配置。如果存在旧 key，执行一次性迁移。"""
        # 1) 新 key 已存在 → 直接加载
        try:
            if self._redis.exists(self._redis_key):
                self._load_from_redis()
                return
        except Exception:
            # Redis failure — fall through to defaults
            return

        # 2) 检查旧 key（兼容迁移）
        try:
            exchange = self._node_id.rsplit("_", 1)[0] if "_" in self._node_id else self._node_id
            old_key = f"ztrade:runtime_config:{exchange}"

            if self._redis.exists(old_key):
                old_data = self._redis.hgetall(old_key)
                if old_data:
                    # Decode bytes
                    decoded = {
                        (k.decode() if isinstance(k, bytes) else k):
                        (v.decode() if isinstance(v, bytes) else v)
                        for k, v in old_data.items()
                    }
                    logger.info(
                        "Migrating RuntimeConfig: %s -> %s (%d params)",
                        old_key, self._redis_key, len(decoded),
                    )
                    self._redis.hmset(self._redis_key, decoded)
                    self._redis.delete(old_key)
                    self._load_from_redis()
                    return
        except Exception:
            logger.warning("RuntimeConfig migration check failed", exc_info=True)

        # 3) 全新启动 → 写入默认值
        try:
            self._redis.hmset(self._redis_key, {k: str(v) for k, v in DEFAULTS.items()})
            logger.info("RuntimeConfig: initialized with defaults at %s", self._redis_key)
        except Exception:
            pass

    def _load_from_redis(self) -> None:
        try:
            data = self._redis.hgetall(self._redis_key)
            for k, v in data.items():
                key = k.decode() if isinstance(k, bytes) else k
                val = v.decode() if isinstance(v, bytes) else v
                if key in DEFAULTS:
                    try:
                        self._store[key] = float(val)
                    except (ValueError, TypeError):
                        pass  # Keep default on parse error
        except Exception:
            pass  # Redis read failure is non-fatal
