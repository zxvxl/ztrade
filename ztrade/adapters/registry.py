"""交易所适配器注册表 — Registry + Factory Pattern.

添加新交易所只需：
  1. 创建 ztrade/data/adapters/<exchange>_md.py
  2. 创建 ztrade/execution/adapters/<exchange>_executor.py
  3. 在本文件 _auto_register() 中注册两行代码

TradingNode 无需任何修改。
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)


class AdapterRegistry:
    """动态注册表，管理所有交易所的执行器和行情适配器工厂。"""

    def __init__(self) -> None:
        self._executors:   dict[str, Callable[[dict], Any]] = {}
        self._md_adapters: dict[str, Callable[..., Any]]    = {}

    # ── Registration ─────────────────────────────────────────────────────────

    def register_executor(self, exchange: str, factory: Callable[[dict], Any]) -> None:
        """注册执行器工厂。

        Args:
            exchange: 交易所代码（小写），如 "okx", "binance", "bybit"
            factory:  签名 factory(config: dict) -> IExecutor
        """
        self._executors[exchange.lower()] = factory
        logger.debug("Registered executor for: %s", exchange)

    def register_md_adapter(self, exchange: str, factory: Callable[..., Any]) -> None:
        """注册行情 WebSocket 适配器工厂。

        Args:
            exchange: 交易所代码
            factory:  签名 factory(symbols, data_engine, config) -> IMarketDataAdapter
        """
        self._md_adapters[exchange.lower()] = factory
        logger.debug("Registered MD adapter for: %s", exchange)

    # ── Factory methods ───────────────────────────────────────────────────────

    def create_executor(self, exchange: str, mode: str, config: dict) -> Optional[Any]:
        """创建执行器实例。

        Returns:
            执行器实例；paper 模式或未注册时返回 None（调用方应回退到 PaperExecutor）。
        """
        if mode != "live":
            return None

        key = exchange.lower()
        factory = self._executors.get(key)
        if factory is None:
            logger.warning(
                "Exchange '%s' has no live executor registered — falling back to paper", exchange
            )
            return None

        try:
            return factory(config)
        except Exception:
            logger.error("Failed to create %s executor", exchange, exc_info=True)
            return None

    def create_md_adapter(
        self,
        exchange: str,
        mode: str,
        symbols: list[str],
        data_engine: Any,
        connection_manager: Optional[Any] = None,
        config: Optional[dict] = None,
    ) -> Optional[Any]:
        """创建行情 WebSocket 适配器实例。

        Returns:
            适配器实例；paper 模式、无 symbols 或未注册时返回 None。
        """
        if not symbols:
            return None

        key = exchange.lower()
        factory = self._md_adapters.get(key)
        if factory is None:
            logger.warning("Exchange '%s' has no MD adapter registered", exchange)
            return None

        try:
            return factory(
                symbols=symbols,
                data_engine=data_engine,
                connection_manager=connection_manager,
                config=config or {},
            )
        except Exception:
            logger.error("Failed to create %s MD adapter", exchange, exc_info=True)
            return None

    @property
    def supported_exchanges(self) -> list[str]:
        """返回所有已注册（执行器 + 行情适配器均有）的交易所。"""
        return sorted(set(self._executors) & set(self._md_adapters))

    @property
    def registered_executors(self) -> list[str]:
        return sorted(self._executors)

    @property
    def registered_md_adapters(self) -> list[str]:
        return sorted(self._md_adapters)


# ── Global singleton ──────────────────────────────────────────────────────────

_registry: Optional[AdapterRegistry] = None


def get_registry() -> AdapterRegistry:
    """获取全局注册表（懒加载，首次调用时自动注册所有可用适配器）。"""
    global _registry
    if _registry is None:
        _registry = AdapterRegistry()
        _auto_register(_registry)
    return _registry


def _auto_register(registry: AdapterRegistry) -> None:
    """自动发现并注册所有可用的交易所适配器。

    每个交易所只需在此处添加两行注册代码。
    ImportError 会被静默捕获（适配器依赖未安装时降级）。
    """

    # ── OKX ──────────────────────────────────────────────────────────────────
    try:
        from ztrade.execution.adapters.okx_executor import OKXExecutor

        registry.register_executor(
            "okx",
            lambda cfg: OKXExecutor(
                api_key=cfg.get("okx_api_key", ""),
                api_secret=cfg.get("okx_api_secret", ""),
                passphrase=cfg.get("okx_passphrase", ""),
                demo=cfg.get("okx_demo", False),
            ),
        )
    except ImportError:
        logger.debug("OKX executor not available")

    try:
        from ztrade.data.adapters.okx_md import OKXMarketDataAdapter

        registry.register_md_adapter(
            "okx",
            lambda symbols, data_engine, connection_manager, config: OKXMarketDataAdapter(
                symbols=symbols,
                data_engine=data_engine,
                demo=config.get("okx_demo", False),
                connection_manager=connection_manager,
            ),
        )
    except ImportError:
        logger.debug("OKX MD adapter not available")

    # ── Binance ───────────────────────────────────────────────────────────────
    try:
        from ztrade.execution.adapters.binance_executor import BinanceExecutor

        registry.register_executor(
            "binance",
            lambda cfg: BinanceExecutor(
                api_key=cfg.get("binance_api_key", ""),
                api_secret=cfg.get("binance_api_secret", ""),
            ),
        )
    except ImportError:
        logger.debug("Binance executor not available")

    try:
        from ztrade.data.adapters.binance_md import BinanceMarketDataAdapter

        registry.register_md_adapter(
            "binance",
            lambda symbols, data_engine, connection_manager, config: BinanceMarketDataAdapter(
                symbols=symbols,
                data_engine=data_engine,
                connection_manager=connection_manager,
            ),
        )
    except ImportError:
        logger.debug("Binance MD adapter not available")

    # ── Bybit（占位符，待实现适配器后自动生效）────────────────────────────────
    # try:
    #     from ztrade.execution.adapters.bybit_executor import BybitExecutor
    #     registry.register_executor("bybit", lambda cfg: BybitExecutor(...))
    # except ImportError:
    #     pass

    logger.info(
        "Adapter registry ready — executors: %s | MD adapters: %s",
        registry.registered_executors,
        registry.registered_md_adapters,
    )
