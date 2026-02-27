"""Two-level cache: L1 local memory + L2 Redis.

Reference: ADR-014 (Cache layer design)

Five data domains:
- account: dict (single writer: Portfolio)
- positions: dict[str, Position] (single writer: Portfolio)
- orders: dict[str, Order] (single writer: ExecutionEngine)
- symbol_daily_pnl: dict[str, Decimal] (single writer: Portfolio)
- candles: dict[str, deque[Candle]] (single writer: DataEngine, last N bars)

TTL policy:
- orders: terminal orders expire after 24h
- candles: max 500 bars per instrument/interval pair

Key naming: state:{node_id}:*
"""

from __future__ import annotations

import logging
import time
from collections import deque
from decimal import Decimal
from typing import Any

logger = logging.getLogger(__name__)

# Maximum number of candle bars retained per instrument/interval pair.
MAX_CANDLE_BARS = 500

# TTL for terminal orders in seconds (24 hours).
ORDER_TERMINAL_TTL_S = 24 * 3600

# Terminal order statuses that trigger TTL cleanup.
_TERMINAL_ORDER_STATUSES = frozenset({"FILLED", "CANCELED", "EXPIRED", "REJECTED", "DENIED"})


class CacheKey:
    """Standardized Redis key generator.

    命名规范: {namespace}:{node_id}:{resource}[:{identifier}]
    - namespace: state | cmd | config | pub
    - node_id:   {exchange}_{mode}，如 binance_live
    - resource:  account | position | order | candle | bracket | risk
    - identifier: 可选，如 symbol、client_order_id

    使用示例:
        key = CacheKey.account("binance_live")
        # => "state:binance_live:account"
    """

    # ── state 命名空间 ───────────────────────────────────────

    @staticmethod
    def state(node_id: str) -> str:
        """节点心跳/状态 HASH"""
        return f"state:{node_id}"

    @staticmethod
    def account(node_id: str) -> str:
        """账户信息 HASH"""
        return f"state:{node_id}:account"

    @staticmethod
    def position(node_id: str, symbol: str) -> str:
        """持仓 HASH"""
        return f"state:{node_id}:position:{symbol}"

    @staticmethod
    def position_pattern(node_id: str) -> str:
        """SCAN 模式: 获取所有持仓 key"""
        return f"state:{node_id}:position:*"

    @staticmethod
    def order(node_id: str, client_order_id: str) -> str:
        """订单 HASH"""
        return f"state:{node_id}:order:{client_order_id}"

    @staticmethod
    def order_pattern(node_id: str) -> str:
        """SCAN 模式: 获取所有活跃订单 key"""
        return f"state:{node_id}:order:*"

    @staticmethod
    def orders(node_id: str) -> str:
        return f"state:{node_id}:orders"

    @staticmethod
    def candle(node_id: str, instrument_id: str, interval: str) -> str:
        """K线 HASH"""
        return f"state:{node_id}:candle:{instrument_id}:{interval}"

    @staticmethod
    def daily_pnl(node_id: str, symbol: str) -> str:
        return f"state:{node_id}:daily_pnl:{symbol}"

    @staticmethod
    def bracket(node_id: str, position_id: str) -> str:
        """止盈止损 HASH"""
        return f"state:{node_id}:bracket:{position_id}"

    @staticmethod
    def bracket_pattern(node_id: str) -> str:
        """SCAN 模式: 获取所有 bracket key"""
        return f"state:{node_id}:bracket:*"

    # ── cmd 命名空间 ─────────────────────────────────────────

    @staticmethod
    def cmd(node_id: str) -> str:
        """命令队列 LIST"""
        return f"cmd:{node_id}"

    @staticmethod
    def cmd_reply(node_id: str) -> str:
        """命令回复 LIST"""
        return f"cmd:{node_id}:reply"

    # ── config 命名空间 ──────────────────────────────────────

    @staticmethod
    def config_risk(node_id: str) -> str:
        """风控参数 HASH"""
        return f"config:{node_id}:risk"

    # ── pub 命名空间 ─────────────────────────────────────────

    @staticmethod
    def pub_alert(node_id: str) -> str:
        """告警 Pub/Sub 频道"""
        return f"pub:{node_id}:alert"


class Cache:
    """L1 in-memory cache with optional L2 Redis backing.

    In Backtest mode, pass redis_client=None; the cache operates purely in memory.
    In Live/Paper mode, provide a redis.Redis instance for cross-process sharing.

    Read path: L1 hit -> return; L1 miss -> L2 read -> populate L1 -> return.
    Write path: write L1 (always); write L2 if redis_client is available.
    """

    def __init__(self, node_id: str, redis_client: Any | None = None) -> None:
        self._node_id = node_id
        self._redis = redis_client

        # L1 local stores
        self._account: dict[str, Any] = {}
        self._positions: dict[str, Any] = {}  # position_id -> position-like dict/object
        self._orders: dict[str, Any] = {}  # client_order_id -> order-like dict/object
        self._order_expiry: dict[str, float] = {}  # client_order_id -> expiry timestamp
        self._symbol_daily_pnl: dict[str, Decimal] = {}
        self._candles: dict[str, deque] = {}  # "{instrument_id}:{interval}" -> deque

    # ---- Account ----

    def get_account(self) -> dict[str, Any]:
        return dict(self._account)

    def update_account(self, account: dict[str, Any]) -> None:
        self._account.update(account)
        self._sync_to_redis(CacheKey.account(self._node_id), account)

    # ---- Positions ----

    def get_position(self, position_id: str) -> Any | None:
        return self._positions.get(position_id)

    def get_all_positions(self) -> dict[str, Any]:
        return dict(self._positions)

    def add_position(self, position_id: str, position: Any) -> None:
        self._positions[position_id] = position
        self._sync_to_redis(
            CacheKey.position(self._node_id, position_id), self._serialize(position)
        )

    def update_position(self, position_id: str, position: Any) -> None:
        self._positions[position_id] = position
        self._sync_to_redis(
            CacheKey.position(self._node_id, position_id), self._serialize(position)
        )

    def remove_position(self, position_id: str) -> None:
        self._positions.pop(position_id, None)
        if self._redis:
            try:
                self._redis.delete(CacheKey.position(self._node_id, position_id))
            except Exception:
                logger.warning("Failed to delete position key from Redis", exc_info=True)

    # ---- Orders ----

    def get_order(self, client_order_id: str) -> Any | None:
        self._maybe_expire_order(client_order_id)
        return self._orders.get(client_order_id)

    def get_all_orders(self) -> dict[str, Any]:
        self._purge_expired_orders()
        return dict(self._orders)

    def add_order(self, client_order_id: str, order: Any) -> None:
        self._orders[client_order_id] = order
        self._sync_to_redis(
            CacheKey.order(self._node_id, client_order_id), self._serialize(order)
        )

    def update_order(self, client_order_id: str, order: Any) -> None:
        self._orders[client_order_id] = order
        status = self._get_status(order)
        if status in _TERMINAL_ORDER_STATUSES:
            self._order_expiry[client_order_id] = time.monotonic() + ORDER_TERMINAL_TTL_S
        self._sync_to_redis(
            CacheKey.order(self._node_id, client_order_id), self._serialize(order)
        )

    # ---- Symbol daily PnL ----

    def get_symbol_daily_pnl(self, symbol: str) -> Decimal:
        return self._symbol_daily_pnl.get(symbol, Decimal(0))

    def get_all_daily_pnl(self) -> dict[str, Decimal]:
        return dict(self._symbol_daily_pnl)

    def update_symbol_daily_pnl(self, symbol: str, pnl: Decimal) -> None:
        self._symbol_daily_pnl[symbol] = pnl
        self._sync_to_redis(CacheKey.daily_pnl(self._node_id, symbol), str(pnl))

    def reset_daily_pnl(self) -> None:
        self._symbol_daily_pnl.clear()

    # ---- Candles ----

    def get_candles(self, instrument_id: str, interval: str, n: int | None = None) -> list:
        key = f"{instrument_id}:{interval}"
        buf = self._candles.get(key)
        if buf is None:
            return []
        if n is None or n >= len(buf):
            return list(buf)
        return list(buf)[-n:]

    def add_candle(self, instrument_id: str, interval: str, candle: Any) -> None:
        key = f"{instrument_id}:{interval}"
        if key not in self._candles:
            self._candles[key] = deque(maxlen=MAX_CANDLE_BARS)
        self._candles[key].append(candle)

    def add_candles(self, instrument_id: str, interval: str, candles: list) -> None:
        key = f"{instrument_id}:{interval}"
        if key not in self._candles:
            self._candles[key] = deque(maxlen=MAX_CANDLE_BARS)
        self._candles[key].extend(candles)

    # ---- State recovery ----

    def recover_from_redis(self, node_id: str) -> dict[str, Any]:
        """Recover L1 state from Redis (L2) after restart.

        Scans position/order keys and loads account hash.
        Returns count statistics: {"positions": n, "orders": n, "account": bool}.
        """
        if self._redis is None:
            return {"positions": 0, "orders": 0, "account": False}

        pos_count = 0
        order_count = 0
        account_loaded = False

        # Positions
        cursor = 0
        prefix = CacheKey.position_pattern(node_id)
        while True:
            cursor, keys = self._redis.scan(cursor=cursor, match=prefix, count=100)
            for key in keys:
                data = self._redis.hgetall(key)
                if data:
                    # Extract position_id from key: state:{node_id}:position:{id}
                    position_id = key if isinstance(key, str) else key.decode()
                    position_id = position_id.split(":", 3)[3]
                    # Decode bytes if needed
                    decoded = {
                        (k.decode() if isinstance(k, bytes) else k): (v.decode() if isinstance(v, bytes) else v)
                        for k, v in data.items()
                    }
                    self._positions[position_id] = decoded
                    pos_count += 1
            if cursor == 0:
                break

        # Orders
        cursor = 0
        prefix = CacheKey.order_pattern(node_id)
        while True:
            cursor, keys = self._redis.scan(cursor=cursor, match=prefix, count=100)
            for key in keys:
                data = self._redis.hgetall(key)
                if data:
                    client_order_id = key if isinstance(key, str) else key.decode()
                    client_order_id = client_order_id.split(":", 3)[3]
                    decoded = {
                        (k.decode() if isinstance(k, bytes) else k): (v.decode() if isinstance(v, bytes) else v)
                        for k, v in data.items()
                    }
                    self._orders[client_order_id] = decoded
                    order_count += 1
            if cursor == 0:
                break

        # Account
        acct_key = CacheKey.account(node_id)
        data = self._redis.hgetall(acct_key)
        if data:
            decoded = {
                (k.decode() if isinstance(k, bytes) else k): (v.decode() if isinstance(v, bytes) else v)
                for k, v in data.items()
            }
            self._account.update(decoded)
            account_loaded = True

        return {"positions": pos_count, "orders": order_count, "account": account_loaded}

    # ---- Internal helpers ----

    def _sync_to_redis(self, key: str, value: Any) -> None:
        if self._redis is None:
            return
        try:
            if isinstance(value, dict):
                self._redis.hset(key, mapping=value)
            else:
                self._redis.set(key, value)
        except Exception:
            logger.warning("Failed to sync key '%s' to Redis", key, exc_info=True)

    def _maybe_expire_order(self, client_order_id: str) -> None:
        expiry = self._order_expiry.get(client_order_id)
        if expiry is not None and time.monotonic() > expiry:
            self._orders.pop(client_order_id, None)
            self._order_expiry.pop(client_order_id, None)

    def _purge_expired_orders(self) -> None:
        now = time.monotonic()
        expired = [oid for oid, exp in self._order_expiry.items() if now > exp]
        for oid in expired:
            self._orders.pop(oid, None)
            self._order_expiry.pop(oid, None)

    @staticmethod
    def _serialize(obj: Any) -> Any:
        if hasattr(obj, "to_dict"):
            return obj.to_dict()
        if hasattr(obj, "__dict__"):
            return {k: str(v) if isinstance(v, Decimal) else v for k, v in obj.__dict__.items()}
        return obj

    @staticmethod
    def _get_status(order: Any) -> str:
        if hasattr(order, "status"):
            s = order.status
            return s.name if hasattr(s, "name") else str(s)
        if isinstance(order, dict):
            return str(order.get("status", ""))
        return ""
