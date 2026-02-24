"""决策链路追踪核心模型

提供 SignalTrace, RiskCheckTrace, OrderIntent 等核心数据模型，
用于记录和追踪从信号生成到订单完成的完整决策链路。

Ref: docs/DECISION_TRACEABILITY_DESIGN.md
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum
from typing import Any, Dict, List, Optional
import uuid


# =============================================================================
# Signal Trace (信号溯源)
# =============================================================================

@dataclass(frozen=True)
class CandleSnapshot:
    """K线快照"""
    interval: str  # 1m, 5m, 1h, etc.
    open_time_ms: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal


@dataclass(frozen=True)
class MarketSnapshot:
    """策略决策时的市场快照"""
    timestamp_ms: int
    symbol: str
    current_price: Decimal
    bid_price: Decimal
    ask_price: Decimal
    
    # K线信息
    candles: Dict[str, CandleSnapshot] = field(default_factory=dict)
    
    # 技术指标 (策略实际使用的指标值)
    indicators: Dict[str, Any] = field(default_factory=dict)
    
    # 市场状态
    volume_24h: Optional[Decimal] = None
    volatility_24h: Optional[Decimal] = None
    funding_rate: Optional[Decimal] = None


@dataclass(frozen=True)
class ConditionMet:
    """触发的具体条件"""
    condition_id: str
    condition_name: str
    description: str
    values: Dict[str, Any] = field(default_factory=dict)
    importance: str = "major"  # critical | major | minor


@dataclass(frozen=True)
class SignalTrace:
    """信号溯源记录 - 解释"为什么开仓"
    
    当策略生成信号时创建，记录决策时的完整上下文。
    """
    trace_id: str  # 与 signal_id 相同
    
    # 基本信息
    timestamp_ms: int
    source: str  # INTERNAL | EXTERNAL
    strategy_name: str
    symbol: str
    direction: str  # LONG | SHORT | EXIT
    
    # 市场快照
    market_snapshot: MarketSnapshot
    
    # 决策条件详情
    decision_conditions: List[ConditionMet] = field(default_factory=list)
    
    # 策略参数快照
    strategy_params: Dict[str, Any] = field(default_factory=dict)
    
    # 原始reason字段
    reason_text: Optional[str] = None
    
    @staticmethod
    def generate_id() -> str:
        return f"sig-{uuid.uuid4().hex[:12]}"


# =============================================================================
# Risk Check Trace (风控检查明细)
# =============================================================================

@dataclass(frozen=True)
class RuleCheckDetail:
    """单条风控规则的检查详情"""
    rule_id: str
    rule_name: str
    outcome: str  # PASS | REJECT | REDUCE | ALERT | SKIPPED
    
    # 检查时的阈值和当前值
    threshold_value: Optional[str] = None
    current_value: Optional[str] = None
    
    # 计算详情
    calculation_details: Dict[str, Any] = field(default_factory=dict)
    
    # 动作
    action_taken: str = "none"  # none | reduced | rejected | alerted
    original_qty: Optional[Decimal] = None
    adjusted_qty: Optional[Decimal] = None
    
    # 跳过的原因 (当 outcome == SKIPPED)
    skip_reason: Optional[str] = None
    
    # 时间戳
    check_timestamp_ms: int = 0
    
    # 可视化用
    percentage: Optional[float] = None  # 当前值占阈值的百分比
    severity: str = "info"  # info | warning | danger


@dataclass(frozen=True)
class RiskCheckTrace:
    """风控检查完整记录"""
    trace_id: str  # 关联 signal_id
    
    # 检查结果汇总
    final_decision: str  # APPROVED | DENIED | REDUCED
    final_quantity: Decimal
    original_quantity: Decimal
    
    # 逐条规则检查详情 (按执行顺序)
    rule_checks: List[RuleCheckDetail] = field(default_factory=list)
    
    # 最终原因
    reject_reason: Optional[str] = None
    triggered_rules: List[str] = field(default_factory=list)
    
    # 风险快照 (检查时的账户状态)
    risk_snapshot: Optional[Dict[str, Any]] = None
    
    # 建议 (给策略师)
    suggestions: List[str] = field(default_factory=list)
    
    # 时间戳
    check_start_ms: int = 0
    check_end_ms: int = 0
    
    @property
    def check_duration_ms(self) -> int:
        return self.check_end_ms - self.check_start_ms


# =============================================================================
# Order Intent (订单意图)
# =============================================================================

class IntentStatus(str, Enum):
    """订单意图状态"""
    PENDING = "PENDING"           # 等待风控检查
    APPROVED = "APPROVED"         # 风控通过，等待提交
    SUBMITTING = "SUBMITTING"     # 正在提交到交易所
    SUBMITTED = "SUBMITTED"       # 已提交
    PARTIAL_FILLED = "PARTIAL_FILLED"  # 部分成交
    FILLED = "FILLED"             # 完全成交
    CANCELLED = "CANCELLED"       # 已取消
    REJECTED = "REJECTED"         # 被拒绝
    EXPIRED = "EXPIRED"           # 已过期


@dataclass(frozen=True)
class StatusTransition:
    """状态转换记录"""
    from_status: str
    to_status: str
    timestamp_ms: int
    actor: str  # system | user | exchange | risk_engine
    reason: Optional[str] = None


@dataclass
class OrderIntent:
    """订单意图 - 从信号到订单的完整意图"""
    intent_id: str
    
    # 关联ID
    signal_id: str
    trace_id: Optional[str] = None
    
    # 交易所
    exchange: str = ""
    
    # 基本信息
    symbol: str = ""
    direction: str = ""  # LONG | SHORT | EXIT
    action: str = ""  # OPEN | CLOSE | MODIFY
    
    # 数量信息
    requested_qty: Decimal = Decimal("0")
    approved_qty: Decimal = Decimal("0")
    filled_qty: Decimal = Decimal("0")
    
    # 价格信息
    entry_price: Optional[Decimal] = None
    stop_loss: Optional[Decimal] = None
    take_profit: Optional[Decimal] = None
    
    # 状态
    status: IntentStatus = IntentStatus.PENDING
    status_history: List[StatusTransition] = field(default_factory=list)
    
    # 关联订单
    parent_order_id: Optional[str] = None
    tp_order_id: Optional[str] = None
    sl_order_id: Optional[str] = None
    
    # 时间戳
    created_at_ms: int = 0
    updated_at_ms: int = 0
    
    def transition_to(
        self, 
        new_status: IntentStatus, 
        actor: str = "system",
        reason: Optional[str] = None,
        timestamp_ms: Optional[int] = None
    ) -> None:
        """状态转换"""
        if timestamp_ms is None:
            import time
            timestamp_ms = int(time.time() * 1000)
        
        transition = StatusTransition(
            from_status=self.status.value,
            to_status=new_status.value,
            timestamp_ms=timestamp_ms,
            actor=actor,
            reason=reason
        )
        self.status_history.append(transition)
        self.status = new_status
        self.updated_at_ms = timestamp_ms
    
    @property
    def is_active(self) -> bool:
        """是否为活跃意图"""
        return self.status in (
            IntentStatus.PENDING,
            IntentStatus.APPROVED,
            IntentStatus.SUBMITTING,
            IntentStatus.SUBMITTED,
            IntentStatus.PARTIAL_FILLED,
        )
    
    @property
    def is_closed(self) -> bool:
        """是否已关闭"""
        return self.status in (
            IntentStatus.FILLED,
            IntentStatus.CANCELLED,
            IntentStatus.REJECTED,
            IntentStatus.EXPIRED,
        )
    
    @staticmethod
    def generate_id() -> str:
        return f"int-{uuid.uuid4().hex[:12]}"


# =============================================================================
# Bracket Order Tracking (TP/SL追踪)
# =============================================================================

@dataclass(frozen=True)
class BracketTriggerSnapshot:
    """TP/SL触发时的市场快照"""
    triggered_at_ms: int
    triggered_price: Decimal
    
    # 触发前后的市场数据
    price_1m_before: Optional[Decimal] = None
    price_1m_after: Optional[Decimal] = None
    high: Optional[Decimal] = None
    low: Optional[Decimal] = None
    
    # 相关指标
    rsi: Optional[float] = None
    volume: Optional[Decimal] = None
    
    # 复盘分析
    analysis: Optional[str] = None


@dataclass
class BracketOrderStatus:
    """止盈止损订单追踪状态"""
    parent_order_id: str
    
    # TP/SL订单ID
    tp_order_id: Optional[str] = None
    sl_order_id: Optional[str] = None
    
    # 设置参数
    tp_price: Optional[Decimal] = None
    sl_price: Optional[Decimal] = None
    
    # 当前状态
    tp_status: Optional[str] = None
    sl_status: Optional[str] = None
    
    # 触发记录
    triggered_order: Optional[str] = None  # 'TP' | 'SL' | None
    trigger_snapshot: Optional[BracketTriggerSnapshot] = None
    
    # 实时计算字段
    current_distance_tp_pct: Optional[float] = None
    current_distance_sl_pct: Optional[float] = None
    
    updated_at_ms: int = 0
    
    def update_distance(self, current_price: Decimal) -> None:
        """更新距离TP/SL的百分比"""
        if self.tp_price and current_price > 0:
            self.current_distance_tp_pct = float(
                (self.tp_price - current_price) / current_price * 100
            )
        if self.sl_price and current_price > 0:
            self.current_distance_sl_pct = float(
                (current_price - self.sl_price) / current_price * 100
            )


# =============================================================================
# Full Trace (完整链路)
# =============================================================================

@dataclass
class FullDecisionTrace:
    """完整决策链路
    
    包含从信号生成到订单完成的完整追踪信息。
    """
    # 信号溯源
    signal_trace: Optional[SignalTrace] = None
    
    # 风控检查
    risk_check_trace: Optional[RiskCheckTrace] = None
    
    # 订单意图
    order_intent: Optional[OrderIntent] = None
    
    # 订单事件历史
    order_events: List[Dict[str, Any]] = field(default_factory=list)
    
    # TP/SL状态
    bracket_status: Optional[BracketOrderStatus] = None
    
    @property
    def signal_id(self) -> Optional[str]:
        if self.signal_trace:
            return self.signal_trace.trace_id
        return None
    
    @property
    def final_status(self) -> str:
        """获取最终状态摘要"""
        if self.order_intent:
            return self.order_intent.status.value
        if self.risk_check_trace:
            return self.risk_check_trace.final_decision
        return "UNKNOWN"
