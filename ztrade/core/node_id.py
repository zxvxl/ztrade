"""Node ID 生成与验证工具。

node_id 格式: {exchange}_{mode}
示例: binance_live, binance_paper, okx_live

规则:
- exchange: 小写字母 + 数字, 2-20 字符
- mode: 必须是 "live" 或 "paper"
- node_id 在单进程内唯一（不允许同时运行两个 binance_live）
"""

from __future__ import annotations

import re

_EXCHANGE_PATTERN = re.compile(r"^[a-z][a-z0-9]{1,19}$")
_VALID_MODES = frozenset({"live", "paper"})


def make_node_id(exchange: str, mode: str) -> str:
    """生成 node_id。

    Args:
        exchange: 交易所名称，如 "binance"
        mode: 交易模式，如 "live" 或 "paper"

    Returns:
        node_id，如 "binance_live"

    Raises:
        ValueError: exchange 或 mode 格式不合法
    """
    exchange = exchange.lower().strip()
    if not _EXCHANGE_PATTERN.match(exchange):
        raise ValueError(f"Invalid exchange name: {exchange!r}")

    mode = mode.lower().strip()
    if mode not in _VALID_MODES:
        raise ValueError(f"Invalid mode: {mode!r}. Must be one of {_VALID_MODES}")

    return f"{exchange}_{mode}"


def parse_node_id(node_id: str) -> tuple[str, str]:
    """解析 node_id 为 (exchange, mode)。

    Args:
        node_id: 如 "binance_live"

    Returns:
        ("binance", "live")

    Raises:
        ValueError: 格式不合法
    """
    parts = node_id.rsplit("_", 1)
    if len(parts) != 2:
        raise ValueError(f"Invalid node_id format: {node_id!r}")

    exchange, mode_str = parts
    if not _EXCHANGE_PATTERN.match(exchange):
        raise ValueError(f"Invalid exchange in node_id: {exchange!r}")

    if mode_str not in _VALID_MODES:
        raise ValueError(f"Invalid mode in node_id: {mode_str!r}")

    return exchange, mode_str
