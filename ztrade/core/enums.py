"""ztrade/core/enums.py

统一枚举定义入口。
- 已有枚举: 从原模块 re-export（保持向后兼容）
- 新增枚举: 在此定义
"""

from __future__ import annotations

from enum import Enum

# ── Re-export 已有枚举（不改原文件，不改已有 import）──────────
from ztrade.core.events.market import Interval, SignalType
from ztrade.core.events.risk import RiskDecision
from ztrade.core.events.system import AlertLevel
from ztrade.core.events.order import OrderEvent           # 非 Enum，但常用
from ztrade.core.entities.position import PositionSide
from ztrade.core.entities.order import OrderStatus
from ztrade.core.decision_trace import IntentStatus
from ztrade.trading_node.node import NodeState
from ztrade.infra.connection_manager import ConnectionStatus


# ── 新增: 交易模式 ──────────────────────────────────────────
class TradingMode(str, Enum):
    """交易模式，用于构成 node_id"""
    LIVE = "live"
    PAPER = "paper"


# ── 新增: 风控引擎状态 ──────────────────────────────────────
class EngineState(str, Enum):
    """RiskEngine 运行状态"""
    READY = "READY"
    HALTED = "HALTED"


# ── 新增: 平仓原因 ──────────────────────────────────────────
class CloseReason(str, Enum):
    """头寸关闭原因，写入 order_intents / 日志"""
    TP = "TP"                    # 止盈触发
    SL = "SL"                    # 止损触发
    R1_HALT = "R1_halt"          # R1 日亏损熔断强平
    R5_MARGIN = "R5_margin"      # R5 保证金超限强平
    MANUAL = "manual"            # 用户手动平仓
    STRATEGY_EXIT = "strategy_exit"  # 策略主动 EXIT 信号


# ── 新增: 命令类型 ───────────────────────────────────────────
class CommandType(str, Enum):
    """WebAPI / AI 下发到 TradingNode 的命令"""
    SHUTDOWN = "SHUTDOWN"
    RESTART = "RESTART"
    PAUSE = "PAUSE"
    RESUME = "RESUME"
    PING = "PING"
    CLOSE_POSITION = "CLOSE_POSITION"    # 手动平仓
    STOP_STRATEGY = "STOP_STRATEGY"      # 停止策略


# ── 新增: 告警类型 ───────────────────────────────────────────
class AlertType(str, Enum):
    """告警分类，用于 alert_history.type"""
    DATA_STALE = "data_stale"
    RISK_TRIGGER = "risk_trigger"
    NODE_DEGRADED = "node_degraded"
    ORDER_FAILED = "order_failed"
    SYSTEM_ERROR = "system_error"


# ── 新增: 告警严重级别 ──────────────────────────────────────
class AlertSeverity(str, Enum):
    """告警严重度，用于 alert_history.severity"""
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


# ── 新增: 告警状态 ───────────────────────────────────────────
class AlertStatus(str, Enum):
    """告警处理状态"""
    ACTIVE = "active"
    ACKNOWLEDGED = "acknowledged"
    DISMISSED = "dismissed"


# ── 新增: AI Tier ────────────────────────────────────────────
class AITier(int, Enum):
    """AI 自主级别"""
    TIER1 = 1    # 静默执行（日志/分析）
    TIER2 = 2    # 建议卡片（需用户确认或超时降级）
    TIER3 = 3    # 强制确认（30min 过期）


# ── 新增: 止盈止损状态 ──────────────────────────────────────
class BracketStatus(str, Enum):
    """TP/SL 订单状态"""
    PENDING = "PENDING"
    ACTIVE = "ACTIVE"
    TRIGGERED = "TRIGGERED"
    FAILED = "FAILED"
    CANCELED = "CANCELED"


# ── 新增: 风控规则 ID ────────────────────────────────────────
class RiskRule(str, Enum):
    """风控规则标识，用于 triggered_rules 数组"""
    R0 = "R0"    # FilterChain 预检
    R1 = "R1"    # 日亏损熔断
    R2 = "R2"    # 单笔风险
    R3 = "R3"    # 品种仓位
    R4 = "R4"    # 品种日亏损
    R5 = "R5"    # 保证金使用
    R6 = "R6"    # 同向敞口
    R7 = "R7"    # 最大杠杆
    R8 = "R8"    # 清算距离


# ── 新增: 审计日志 actor 类型 ────────────────────────────────
class ActorType(str, Enum):
    """操作发起者类型，用于审计日志"""
    USER = "user"
    AI = "ai"
    SYSTEM = "system"


# ── 新增: 审计日志事件类型 ──────────────────────────────────
class AuditEventType(str, Enum):
    """审计事件分类"""
    CONFIG_CHANGE = "config_change"
    COMMAND = "command"
    RISK_OVERRIDE = "risk_override"
    MANUAL_CLOSE = "manual_close"
    AI_SUGGESTION = "ai_suggestion"
    AI_ACTION = "ai_action"


__all__ = [
    # 已有
    "Interval", "SignalType", "RiskDecision", "AlertLevel",
    "PositionSide", "OrderStatus", "IntentStatus", "NodeState",
    "ConnectionStatus",
    # 新增
    "TradingMode", "EngineState", "CloseReason", "CommandType",
    "AlertType", "AlertSeverity", "AlertStatus", "AITier",
    "BracketStatus", "RiskRule", "ActorType", "AuditEventType",
]
