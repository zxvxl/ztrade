"""RiskEngine决策追踪集成

在风控检查过程中记录RiskCheckTrace，用于后续的决策透明化展示。

使用示例:
    tracer = RiskTracer(decision_store)
    tracer.trace_signal(signal_event, market_snapshot, strategy_params)
    
    # 在风控检查后
    tracer.complete_risk_check(decision_event)
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Optional

from ztrade.core.decision_trace import (
    ConditionMet,
    MarketSnapshot,
    RiskCheckTrace,
    RuleCheckDetail,
    SignalTrace,
)
from ztrade.core.events.market import SignalEvent, SignalType
from ztrade.core.events.risk import RiskDecision, RiskDecisionEvent
from ztrade.infra.decision_store import DecisionStore


@dataclass
class RiskTraceContext:
    """风控追踪上下文"""
    signal_id: str
    start_ms: int
    rule_checks: List[RuleCheckDetail] = field(default_factory=list)
    original_qty: Decimal = Decimal("0")
    current_qty: Decimal = Decimal("0")
    triggered_rules: List[str] = field(default_factory=list)
    suggestions: List[str] = field(default_factory=list)


class RiskTracer:
    """风控追踪器
    
    在RiskEngine中集成，记录风控检查的完整过程。
    """

    def __init__(self, store: Optional[DecisionStore] = None) -> None:
        self._store = store
        self._active_traces: Dict[str, RiskTraceContext] = {}

    def set_store(self, store: DecisionStore) -> None:
        """设置存储"""
        self._store = store

    def trace_signal(
        self,
        signal: SignalEvent,
        market_snapshot: MarketSnapshot,
        strategy_params: Optional[Dict[str, Any]] = None,
        decision_conditions: Optional[List[ConditionMet]] = None,
        reason_text: Optional[str] = None,
    ) -> str:
        """记录信号溯源
        
        在RiskEngine收到信号时调用，记录信号生成时的市场快照和决策条件。
        
        Args:
            signal: 信号事件
            market_snapshot: 市场快照
            strategy_params: 策略参数快照
            decision_conditions: 触发的决策条件
            reason_text: 信号原因文本
            
        Returns:
            trace_id: 追踪ID
        """
        if self._store is None:
            return signal.event_id if hasattr(signal, 'event_id') else ""
        
        # 确定direction
        direction = "EXIT"
        if hasattr(signal, 'signal_type'):
            if signal.signal_type == SignalType.LONG:
                direction = "LONG"
            elif signal.signal_type == SignalType.SHORT:
                direction = "SHORT"
        
        # 创建SignalTrace
        trace = SignalTrace(
            trace_id=signal.event_id if hasattr(signal, 'event_id') else SignalTrace.generate_id(),
            timestamp_ms=signal.ts_event if hasattr(signal, 'ts_event') else int(time.time() * 1000),
            source=signal.source if hasattr(signal, 'source') else "INTERNAL",
            strategy_name=signal.strategy_id if hasattr(signal, 'strategy_id') else "unknown",
            symbol=signal.instrument_id if hasattr(signal, 'instrument_id') else "",
            direction=direction,
            market_snapshot=market_snapshot,
            decision_conditions=decision_conditions or [],
            strategy_params=strategy_params or {},
            reason_text=reason_text,
        )
        
        # 保存
        self._store.save_signal_trace(trace)
        
        return trace.trace_id

    def start_risk_check(self, signal_id: str, original_qty: Decimal) -> None:
        """开始风控检查
        
        在RiskEngine开始检查信号时调用。
        
        Args:
            signal_id: 信号ID
            original_qty: 原始请求数量
        """
        self._active_traces[signal_id] = RiskTraceContext(
            signal_id=signal_id,
            start_ms=int(time.time() * 1000),
            original_qty=original_qty,
            current_qty=original_qty,
        )

    def record_rule_check(
        self,
        signal_id: str,
        rule_id: str,
        rule_name: str,
        outcome: str,
        threshold: Optional[str] = None,
        current_value: Optional[str] = None,
        calculation_details: Optional[Dict[str, Any]] = None,
        original_qty: Optional[Decimal] = None,
        adjusted_qty: Optional[Decimal] = None,
        percentage: Optional[float] = None,
        severity: str = "info",
    ) -> None:
        """记录单条规则检查
        
        在RiskEngine检查每条规则时调用。
        
        Args:
            signal_id: 信号ID
            rule_id: 规则ID (R1, R2, ...)
            rule_name: 规则名称
            outcome: 结果 (PASS | REJECT | REDUCE | ALERT | SKIPPED)
            threshold: 阈值描述
            current_value: 当前值描述
            calculation_details: 计算详情
            original_qty: 原始数量 (用于REDUCE)
            adjusted_qty: 调整后数量 (用于REDUCE)
            percentage: 当前值占阈值的百分比
            severity: 严重程度
        """
        if signal_id not in self._active_traces:
            return
        
        ctx = self._active_traces[signal_id]
        
        # 确定action_taken
        action_taken = "none"
        if outcome == "REJECT":
            action_taken = "rejected"
        elif outcome == "REDUCE":
            action_taken = "reduced"
            ctx.current_qty = adjusted_qty or ctx.current_qty
        elif outcome == "ALERT":
            action_taken = "alerted"
        
        # 记录触发的规则
        if outcome in ("REJECT", "REDUCE", "ALERT"):
            ctx.triggered_rules.append(rule_id)
        
        # 生成建议
        if outcome == "REJECT" and rule_id == "R1":
            ctx.suggestions.append("当前处于HALTED状态，建议暂停开仓策略")
            ctx.suggestions.append("可手动平仓部分亏损仓位以减少日亏损")
        elif outcome == "REDUCE" and rule_id == "R2":
            ctx.suggestions.append("单笔风险超限，建议降低风险百分比或收紧止损")
        elif outcome == "REJECT" and rule_id == "R4":
            ctx.suggestions.append("单品种日亏损超限，建议暂停该品种交易")
        
        detail = RuleCheckDetail(
            rule_id=rule_id,
            rule_name=rule_name,
            outcome=outcome,
            threshold_value=threshold,
            current_value=current_value,
            calculation_details=calculation_details or {},
            action_taken=action_taken,
            original_qty=original_qty,
            adjusted_qty=adjusted_qty,
            check_timestamp_ms=int(time.time() * 1000),
            percentage=percentage,
            severity=severity,
        )
        
        ctx.rule_checks.append(detail)

    def complete_risk_check(
        self,
        decision_event: RiskDecisionEvent,
        risk_snapshot: Optional[Dict[str, Any]] = None,
    ) -> Optional[RiskCheckTrace]:
        """完成风控检查
        
        在RiskEngine完成所有规则检查后调用，生成完整的RiskCheckTrace。
        
        Args:
            decision_event: 风控决策事件
            risk_snapshot: 风险指标快照
            
        Returns:
            RiskCheckTrace对象
        """
        signal_id = decision_event.signal_event.event_id if hasattr(decision_event.signal_event, 'event_id') else ""
        
        if signal_id not in self._active_traces:
            return None
        
        ctx = self._active_traces[signal_id]
        end_ms = int(time.time() * 1000)
        
        # 确定final_decision
        if decision_event.decision == RiskDecision.APPROVED:
            final_decision = "APPROVED"
        elif decision_event.decision == RiskDecision.DENIED:
            final_decision = "DENIED"
        elif decision_event.decision == RiskDecision.REDUCED:
            final_decision = "REDUCED"
        else:
            final_decision = "UNKNOWN"
        
        trace = RiskCheckTrace(
            trace_id=signal_id,
            final_decision=final_decision,
            final_quantity=decision_event.adjusted_quantity,
            original_quantity=decision_event.original_quantity,
            rule_checks=ctx.rule_checks,
            reject_reason=decision_event.reason if decision_event.decision == RiskDecision.DENIED else None,
            triggered_rules=tuple(ctx.triggered_rules),
            risk_snapshot=risk_snapshot,
            suggestions=ctx.suggestions,
            check_start_ms=ctx.start_ms,
            check_end_ms=end_ms,
        )
        
        # 保存
        if self._store:
            self._store.save_risk_check_trace(trace)
        
        # 清理上下文
        del self._active_traces[signal_id]
        
        return trace

    def create_market_snapshot(
        self,
        symbol: str,
        current_price: Decimal,
        bid_price: Decimal,
        ask_price: Decimal,
        candles: Optional[Dict[str, Any]] = None,
        indicators: Optional[Dict[str, Any]] = None,
        volume_24h: Optional[Decimal] = None,
        volatility_24h: Optional[Decimal] = None,
    ) -> MarketSnapshot:
        """创建市场快照
        
        辅助方法，用于创建MarketSnapshot对象。
        """
        from ztrade.core.decision_trace import CandleSnapshot
        
        candle_snapshots = {}
        if candles:
            for interval, c in candles.items():
                candle_snapshots[interval] = CandleSnapshot(
                    interval=interval,
                    open_time_ms=c.get("open_time_ms", 0),
                    open=Decimal(str(c.get("open", 0))),
                    high=Decimal(str(c.get("high", 0))),
                    low=Decimal(str(c.get("low", 0))),
                    close=Decimal(str(c.get("close", 0))),
                    volume=Decimal(str(c.get("volume", 0))),
                )
        
        return MarketSnapshot(
            timestamp_ms=int(time.time() * 1000),
            symbol=symbol,
            current_price=current_price,
            bid_price=bid_price,
            ask_price=ask_price,
            candles=candle_snapshots,
            indicators=indicators or {},
            volume_24h=volume_24h,
            volatility_24h=volatility_24h,
        )


# 便捷函数: 快速记录风控决策
def quick_record_risk_decision(
    store: DecisionStore,
    decision_event: RiskDecisionEvent,
    rule_results: List[Dict[str, Any]],
    risk_snapshot: Optional[Dict[str, Any]] = None,
) -> RiskCheckTrace:
    """快速记录风控决策
    
    不需要使用RiskTracer上下文，直接根据决策事件和规则结果生成记录。
    
    Args:
        store: 决策存储
        decision_event: 风控决策事件
        rule_results: 规则检查结果列表
        risk_snapshot: 风险指标快照
        
    Returns:
        RiskCheckTrace对象
    """
    signal_id = decision_event.signal_event.event_id if hasattr(decision_event.signal_event, 'event_id') else ""
    
    # 转换规则结果
    rule_checks = []
    triggered_rules = []
    
    for result in rule_results:
        outcome = result.get("outcome", "PASS")
        rule_id = result.get("rule_id", "")
        
        if outcome in ("REJECT", "REDUCE", "ALERT"):
            triggered_rules.append(rule_id)
        
        detail = RuleCheckDetail(
            rule_id=rule_id,
            rule_name=result.get("rule_name", ""),
            outcome=outcome,
            threshold_value=result.get("threshold"),
            current_value=result.get("current_value"),
            calculation_details=result.get("details", {}),
            action_taken=result.get("action", "none"),
            original_qty=result.get("original_qty"),
            adjusted_qty=result.get("adjusted_qty"),
            percentage=result.get("percentage"),
            severity=result.get("severity", "info"),
        )
        rule_checks.append(detail)
    
    # 确定final_decision
    if decision_event.decision == RiskDecision.APPROVED:
        final_decision = "APPROVED"
    elif decision_event.decision == RiskDecision.DENIED:
        final_decision = "DENIED"
    elif decision_event.decision == RiskDecision.REDUCED:
        final_decision = "REDUCED"
    else:
        final_decision = "UNKNOWN"
    
    trace = RiskCheckTrace(
        trace_id=signal_id,
        final_decision=final_decision,
        final_quantity=decision_event.adjusted_quantity,
        original_quantity=decision_event.original_quantity,
        rule_checks=rule_checks,
        triggered_rules=tuple(triggered_rules),
        risk_snapshot=risk_snapshot,
        check_start_ms=int(time.time() * 1000),
        check_end_ms=int(time.time() * 1000),
    )
    
    store.save_risk_check_trace(trace)
    return trace
