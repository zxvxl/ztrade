"""决策链路追踪API路由

提供决策流水、风控检查、订单意图等查询接口。

Ref: docs/DECISION_TRACEABILITY_DESIGN.md §8
"""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from ztrade.core.decision_trace import (
    BracketOrderStatus,
    ConditionMet,
    IntentStatus,
    MarketSnapshot,
    OrderIntent,
    RiskCheckTrace,
    SignalTrace,
)
from ztrade.infra.decision_store import DecisionStore
from ztrade.webapi.response import ok, ok_list

router = APIRouter(prefix="/decisions", tags=["decisions"])

# 全局DecisionStore实例 (在应用启动时初始化)
_decision_store: Optional[DecisionStore] = None


def get_decision_store() -> DecisionStore:
    """获取DecisionStore实例"""
    if _decision_store is None:
        raise RuntimeError("DecisionStore not initialized")
    return _decision_store


def init_decision_store(store: DecisionStore) -> None:
    """初始化DecisionStore"""
    global _decision_store
    _decision_store = store


# =============================================================================
# Pydantic响应模型
# =============================================================================

class ConditionMetOut(BaseModel):
    """触发条件响应模型"""
    condition_id: str
    condition_name: str
    description: str
    values: Dict[str, Any]
    importance: str


class CandleSnapshotOut(BaseModel):
    """K线快照响应模型"""
    interval: str
    open_time_ms: int
    open: str
    high: str
    low: str
    close: str
    volume: str


class MarketSnapshotOut(BaseModel):
    """市场快照响应模型"""
    timestamp_ms: int
    symbol: str
    current_price: str
    bid_price: str
    ask_price: str
    candles: Dict[str, CandleSnapshotOut]
    indicators: Dict[str, Any]
    volume_24h: Optional[str] = None
    volatility_24h: Optional[str] = None


class SignalTraceOut(BaseModel):
    """信号溯源响应模型"""
    trace_id: str
    timestamp_ms: int
    source: str
    strategy_name: str
    symbol: str
    direction: str
    market_snapshot: MarketSnapshotOut
    decision_conditions: List[ConditionMetOut]
    strategy_params: Dict[str, Any]
    reason_text: Optional[str] = None


class RuleCheckDetailOut(BaseModel):
    """规则检查详情响应模型"""
    rule_id: str
    rule_name: str
    outcome: str
    threshold_value: Optional[str] = None
    current_value: Optional[str] = None
    calculation_details: Dict[str, Any]
    action_taken: str
    original_qty: Optional[str] = None
    adjusted_qty: Optional[str] = None
    percentage: Optional[float] = None
    severity: str


class RiskCheckTraceOut(BaseModel):
    """风控检查记录响应模型"""
    trace_id: str
    final_decision: str
    final_quantity: str
    original_quantity: str
    rule_checks: List[RuleCheckDetailOut]
    reject_reason: Optional[str] = None
    triggered_rules: List[str]
    risk_snapshot: Optional[Dict[str, Any]] = None
    suggestions: List[str]
    check_start_ms: int
    check_end_ms: int
    check_duration_ms: int


class StatusTransitionOut(BaseModel):
    """状态转换记录响应模型"""
    from_status: str
    to_status: str
    timestamp_ms: int
    actor: str
    reason: Optional[str] = None


class OrderIntentOut(BaseModel):
    """订单意图响应模型"""
    intent_id: str
    signal_id: str
    trace_id: Optional[str] = None
    exchange: str
    symbol: str
    direction: str
    action: str
    requested_qty: str
    approved_qty: str
    filled_qty: str
    entry_price: Optional[str] = None
    stop_loss: Optional[str] = None
    take_profit: Optional[str] = None
    status: str
    status_history: List[StatusTransitionOut]
    parent_order_id: Optional[str] = None
    tp_order_id: Optional[str] = None
    sl_order_id: Optional[str] = None
    created_at_ms: int
    updated_at_ms: int


class BracketStatusOut(BaseModel):
    """TP/SL状态响应模型"""
    parent_order_id: str
    tp_order_id: Optional[str] = None
    sl_order_id: Optional[str] = None
    tp_price: Optional[str] = None
    sl_price: Optional[str] = None
    tp_status: Optional[str] = None
    sl_status: Optional[str] = None
    triggered_order: Optional[str] = None
    current_distance_tp_pct: Optional[float] = None
    current_distance_sl_pct: Optional[float] = None
    updated_at_ms: int


class FullTraceOut(BaseModel):
    """完整决策链路响应模型"""
    signal_trace: Optional[SignalTraceOut] = None
    risk_check_trace: Optional[RiskCheckTraceOut] = None
    order_intent: Optional[OrderIntentOut] = None
    bracket_status: Optional[BracketStatusOut] = None
    final_status: str


class SignalSummaryOut(BaseModel):
    """信号摘要响应模型"""
    trace_id: str
    timestamp_ms: int
    symbol: str
    strategy_name: str
    direction: str
    source: str
    decision: Optional[str] = None  # APPROVED | DENIED | REDUCED
    intent_status: Optional[str] = None


class RiskStatsOut(BaseModel):
    """风控统计响应模型"""
    total_signals: int
    approved: int
    denied: int
    reduced: int
    approval_rate: float
    denial_rate: float
    rule_trigger_counts: Dict[str, int]


# =============================================================================
# 辅助转换函数
# =============================================================================

def _to_str_decimal(val: Optional[Decimal]) -> Optional[str]:
    """将Decimal转换为字符串"""
    return str(val) if val is not None else None


def _signal_trace_to_out(trace: SignalTrace) -> SignalTraceOut:
    """转换SignalTrace为响应模型"""
    snapshot = trace.market_snapshot
    candles_out = {
        k: CandleSnapshotOut(
            interval=v.interval,
            open_time_ms=v.open_time_ms,
            open=str(v.open),
            high=str(v.high),
            low=str(v.low),
            close=str(v.close),
            volume=str(v.volume),
        )
        for k, v in snapshot.candles.items()
    }

    return SignalTraceOut(
        trace_id=trace.trace_id,
        timestamp_ms=trace.timestamp_ms,
        source=trace.source,
        strategy_name=trace.strategy_name,
        symbol=trace.symbol,
        direction=trace.direction,
        market_snapshot=MarketSnapshotOut(
            timestamp_ms=snapshot.timestamp_ms,
            symbol=snapshot.symbol,
            current_price=str(snapshot.current_price),
            bid_price=str(snapshot.bid_price),
            ask_price=str(snapshot.ask_price),
            candles=candles_out,
            indicators=snapshot.indicators,
            volume_24h=_to_str_decimal(snapshot.volume_24h),
            volatility_24h=_to_str_decimal(snapshot.volatility_24h),
        ),
        decision_conditions=[
            ConditionMetOut(
                condition_id=c.condition_id,
                condition_name=c.condition_name,
                description=c.description,
                values=c.values,
                importance=c.importance,
            )
            for c in trace.decision_conditions
        ],
        strategy_params=trace.strategy_params,
        reason_text=trace.reason_text,
    )


def _risk_check_to_out(trace: RiskCheckTrace) -> RiskCheckTraceOut:
    """转换RiskCheckTrace为响应模型"""
    return RiskCheckTraceOut(
        trace_id=trace.trace_id,
        final_decision=trace.final_decision,
        final_quantity=str(trace.final_quantity),
        original_quantity=str(trace.original_quantity),
        rule_checks=[
            RuleCheckDetailOut(
                rule_id=r.rule_id,
                rule_name=r.rule_name,
                outcome=r.outcome,
                threshold_value=r.threshold_value,
                current_value=r.current_value,
                calculation_details=r.calculation_details,
                action_taken=r.action_taken,
                original_qty=_to_str_decimal(r.original_qty),
                adjusted_qty=_to_str_decimal(r.adjusted_qty),
                percentage=r.percentage,
                severity=r.severity,
            )
            for r in trace.rule_checks
        ],
        reject_reason=trace.reject_reason,
        triggered_rules=trace.triggered_rules,
        risk_snapshot=trace.risk_snapshot,
        suggestions=trace.suggestions,
        check_start_ms=trace.check_start_ms,
        check_end_ms=trace.check_end_ms,
        check_duration_ms=trace.check_duration_ms,
    )


def _intent_to_out(intent: OrderIntent) -> OrderIntentOut:
    """转换OrderIntent为响应模型"""
    return OrderIntentOut(
        intent_id=intent.intent_id,
        signal_id=intent.signal_id,
        trace_id=intent.trace_id,
        exchange=intent.exchange,
        symbol=intent.symbol,
        direction=intent.direction,
        action=intent.action,
        requested_qty=str(intent.requested_qty),
        approved_qty=str(intent.approved_qty),
        filled_qty=str(intent.filled_qty),
        entry_price=_to_str_decimal(intent.entry_price),
        stop_loss=_to_str_decimal(intent.stop_loss),
        take_profit=_to_str_decimal(intent.take_profit),
        status=intent.status.value,
        status_history=[
            StatusTransitionOut(
                from_status=h.from_status,
                to_status=h.to_status,
                timestamp_ms=h.timestamp_ms,
                actor=h.actor,
                reason=h.reason,
            )
            for h in intent.status_history
        ],
        parent_order_id=intent.parent_order_id,
        tp_order_id=intent.tp_order_id,
        sl_order_id=intent.sl_order_id,
        created_at_ms=intent.created_at_ms,
        updated_at_ms=intent.updated_at_ms,
    )


def _bracket_to_out(status: BracketOrderStatus) -> BracketStatusOut:
    """转换BracketOrderStatus为响应模型"""
    return BracketStatusOut(
        parent_order_id=status.parent_order_id,
        tp_order_id=status.tp_order_id,
        sl_order_id=status.sl_order_id,
        tp_price=_to_str_decimal(status.tp_price),
        sl_price=_to_str_decimal(status.sl_price),
        tp_status=status.tp_status,
        sl_status=status.sl_status,
        triggered_order=status.triggered_order,
        current_distance_tp_pct=status.current_distance_tp_pct,
        current_distance_sl_pct=status.current_distance_sl_pct,
        updated_at_ms=status.updated_at_ms,
    )


# =============================================================================
# API端点
# =============================================================================

@router.get("/traces")
def list_signal_traces(
    node_id: Optional[str] = Query(None, description="节点ID过滤"),
    start_ms: Optional[int] = Query(None, description="开始时间戳(ms)"),
    end_ms: Optional[int] = Query(None, description="结束时间戳(ms)"),
    symbol: Optional[str] = Query(None, description="交易对"),
    strategy: Optional[str] = Query(None, description="策略名称"),
    source: Optional[str] = Query(None, description="信号来源: INTERNAL/EXTERNAL"),
    limit: int = Query(100, ge=1, le=1000, description="返回数量限制"),
    offset: int = Query(0, ge=0, description="偏移量"),
):
    """获取信号溯源列表

    返回信号的基本信息列表，可用于决策流水视图。
    """
    store = get_decision_store()

    # 默认查询最近24小时
    if end_ms is None:
        end_ms = int(datetime.now().timestamp() * 1000)
    if start_ms is None:
        start_ms = end_ms - 24 * 60 * 60 * 1000

    traces = store.list_signal_traces(
        start_ms=start_ms,
        end_ms=end_ms,
        symbol=symbol,
        strategy_name=strategy,
        source=source,
        limit=limit,
        offset=offset,
    )

    # 构建摘要
    results = []
    for trace in traces:
        # node_id filtering: check if trace has node_id attribute
        if node_id:
            trace_node_id = getattr(trace, "node_id", None)
            if trace_node_id and trace_node_id != node_id:
                continue

        risk_trace = store.get_risk_check_trace(trace.trace_id)
        intent = store.get_order_intent_by_signal(trace.trace_id)

        results.append({
            "trace_id": trace.trace_id,
            "timestamp_ms": trace.timestamp_ms,
            "symbol": trace.symbol,
            "strategy_name": trace.strategy_name,
            "direction": trace.direction,
            "source": trace.source,
            "decision": risk_trace.final_decision if risk_trace else None,
            "intent_status": intent.status.value if intent else None,
            "reject_reason": risk_trace.reject_reason if risk_trace else None,
            "triggered_rules": list(risk_trace.triggered_rules) if risk_trace and risk_trace.triggered_rules else [],
            "suggestions": risk_trace.suggestions if risk_trace else [],
        })

    total = len(results)
    return ok_list(items=results, total=total, limit=limit, offset=offset)


@router.get("/traces/{signal_id}")
def get_signal_trace(signal_id: str):
    """获取信号溯源详情

    返回信号的完整信息，包括市场快照和触发条件。
    """
    store = get_decision_store()
    trace = store.get_signal_trace(signal_id)

    if not trace:
        raise HTTPException(status_code=404, detail=f"Signal trace not found: {signal_id}")

    return ok(data=_signal_trace_to_out(trace).model_dump())


@router.get("/traces/{signal_id}/full")
def get_full_trace(signal_id: str):
    """获取完整决策链路

    返回从信号生成到订单完成的完整追踪信息。
    """
    store = get_decision_store()
    full_trace = store.get_full_trace(signal_id)

    if not full_trace or not full_trace.signal_trace:
        raise HTTPException(status_code=404, detail=f"Trace not found: {signal_id}")

    data = FullTraceOut(
        signal_trace=_signal_trace_to_out(full_trace.signal_trace) if full_trace.signal_trace else None,
        risk_check_trace=_risk_check_to_out(full_trace.risk_check_trace) if full_trace.risk_check_trace else None,
        order_intent=_intent_to_out(full_trace.order_intent) if full_trace.order_intent else None,
        bracket_status=_bracket_to_out(full_trace.bracket_status) if full_trace.bracket_status else None,
        final_status=full_trace.final_status,
    )
    return ok(data=data.model_dump())


@router.get("/risk-checks/{trace_id}")
def get_risk_check_trace(trace_id: str):
    """获取风控检查详情

    返回风控检查的逐条规则详情。
    """
    store = get_decision_store()
    trace = store.get_risk_check_trace(trace_id)

    if not trace:
        raise HTTPException(status_code=404, detail=f"Risk check trace not found: {trace_id}")

    return ok(data=_risk_check_to_out(trace).model_dump())


@router.get("/risk/stats")
def get_risk_stats(
    node_id: Optional[str] = Query(None, description="节点ID过滤"),
    start_ms: Optional[int] = Query(None, description="开始时间戳(ms)"),
    end_ms: Optional[int] = Query(None, description="结束时间戳(ms)"),
    exchange: Optional[str] = Query(None, description="交易所"),
):
    """获取风控统计

    返回指定时间段内的风控决策统计和各规则触发次数。
    """
    store = get_decision_store()

    # 默认查询最近24小时
    if end_ms is None:
        end_ms = int(datetime.now().timestamp() * 1000)
    if start_ms is None:
        start_ms = end_ms - 24 * 60 * 60 * 1000

    stats = store.get_risk_stats(start_ms, end_ms, exchange)
    return ok(data=stats)


@router.get("/intents")
def list_order_intents(
    node_id: Optional[str] = Query(None, description="节点ID过滤"),
    status: Optional[str] = Query(None, description="意图状态"),
    symbol: Optional[str] = Query(None, description="交易对"),
    exchange: Optional[str] = Query(None, description="交易所"),
    is_active: Optional[bool] = Query(None, description="是否活跃"),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    """获取订单意图列表

    返回订单意图列表，可用于开平仓意图管理视窗。
    """
    store = get_decision_store()

    intent_status = IntentStatus(status) if status else None

    intents = store.list_order_intents(
        status=intent_status,
        symbol=symbol,
        exchange=exchange,
        is_active=is_active,
        limit=limit,
        offset=offset,
    )

    results = [_intent_to_out(i).model_dump() for i in intents]
    return ok_list(items=results, total=len(results), limit=limit, offset=offset)


@router.get("/intents/{intent_id}")
def get_order_intent(intent_id: str):
    """获取订单意图详情"""
    store = get_decision_store()
    intent = store.get_order_intent(intent_id)

    if not intent:
        raise HTTPException(status_code=404, detail=f"Order intent not found: {intent_id}")

    return ok(data=_intent_to_out(intent).model_dump())


@router.get("/brackets/{parent_order_id}")
def get_bracket_status(parent_order_id: str):
    """获取TP/SL状态

    返回止盈止损订单的当前状态和距离信息。
    """
    store = get_decision_store()
    status = store.get_bracket_status(parent_order_id)

    if not status:
        raise HTTPException(status_code=404, detail=f"Bracket status not found: {parent_order_id}")

    return ok(data=_bracket_to_out(status).model_dump())


@router.get("/interceptions")
def list_risk_interceptions(
    node_id: Optional[str] = Query(None, description="节点ID过滤"),
    start_ms: Optional[int] = Query(None, description="开始时间戳(ms)"),
    end_ms: Optional[int] = Query(None, description="结束时间戳(ms)"),
    rule_id: Optional[str] = Query(None, description="规则ID"),
    limit: int = Query(50, ge=1, le=200),
):
    """获取风控拦截列表

    返回被拒绝或削减的信号列表，用于风控拦截明细视图。
    """
    store = get_decision_store()

    # 默认查询最近24小时
    if end_ms is None:
        end_ms = int(datetime.now().timestamp() * 1000)
    if start_ms is None:
        start_ms = end_ms - 24 * 60 * 60 * 1000

    # 查询DENIED和REDUCED的决策
    query = """SELECT r.trace_id, r.final_decision, r.reject_reason, r.triggered_rules,
                  r.final_quantity, r.original_quantity, r.check_start_ms,
                  s.symbol, s.strategy_name, s.direction
           FROM risk_check_traces r
           JOIN signal_traces s ON r.trace_id = s.trace_id
           WHERE r.check_start_ms >= ? AND r.check_start_ms <= ?
             AND r.final_decision IN ('DENIED', 'REDUCED')
           ORDER BY r.check_start_ms DESC LIMIT ?"""
    params: list = [start_ms, end_ms, limit]

    cursor = store._conn.execute(query, params)

    results = []
    for row in cursor:
        triggered_rules = json.loads(row[3]) if row[3] else []

        if rule_id and rule_id not in triggered_rules:
            continue

        results.append({
            "trace_id": row[0],
            "decision": row[1],
            "reject_reason": row[2],
            "triggered_rules": triggered_rules,
            "final_quantity": row[4],
            "original_quantity": row[5],
            "check_start_ms": row[6],
            "symbol": row[7],
            "strategy_name": row[8],
            "direction": row[9],
        })

    return ok(data=results)


@router.get("/stats/timeline")
def decision_timeline(
    node_id: Optional[str] = Query(None, description="节点ID过滤"),
    granularity: str = Query("1h", description="1h|4h|1d"),
    start_ms: Optional[int] = Query(None, description="开始时间戳(ms)"),
    end_ms: Optional[int] = Query(None, description="结束时间戳(ms)"),
):
    """决策时间线统计。按时间粒度聚合 APPROVED/DENIED/REDUCED 数量。"""
    store = get_decision_store()

    if end_ms is None:
        end_ms = int(datetime.now().timestamp() * 1000)
    if start_ms is None:
        start_ms = end_ms - 24 * 60 * 60 * 1000

    # Convert granularity to ms
    gran_map = {"1h": 3600000, "4h": 14400000, "1d": 86400000}
    gran_ms = gran_map.get(granularity, 3600000)

    query = """SELECT
                 (r.check_start_ms / ?) * ? as bucket_ts,
                 SUM(CASE WHEN r.final_decision = 'APPROVED' THEN 1 ELSE 0 END) as approved,
                 SUM(CASE WHEN r.final_decision = 'DENIED' THEN 1 ELSE 0 END) as denied,
                 SUM(CASE WHEN r.final_decision = 'REDUCED' THEN 1 ELSE 0 END) as reduced,
                 COUNT(*) as total
               FROM risk_check_traces r
               WHERE r.check_start_ms >= ? AND r.check_start_ms <= ?
               GROUP BY bucket_ts
               ORDER BY bucket_ts"""

    try:
        cursor = store._conn.execute(query, (gran_ms, gran_ms, start_ms, end_ms))
        buckets = []
        for row in cursor:
            buckets.append({
                "timestamp_ms": int(row[0]),
                "approved": row[1],
                "denied": row[2],
                "reduced": row[3],
                "total": row[4],
            })
    except Exception:
        buckets = []

    return ok(data={"granularity": granularity, "buckets": buckets})


@router.get("/stats/by-strategy")
def decision_by_strategy(
    node_id: Optional[str] = Query(None, description="节点ID过滤"),
    start_ms: Optional[int] = Query(None, description="开始时间戳(ms)"),
    end_ms: Optional[int] = Query(None, description="结束时间戳(ms)"),
):
    """按策略聚合决策统计。"""
    store = get_decision_store()

    if end_ms is None:
        end_ms = int(datetime.now().timestamp() * 1000)
    if start_ms is None:
        start_ms = end_ms - 24 * 60 * 60 * 1000

    query = """SELECT
                 s.strategy_name,
                 COUNT(*) as total_signals,
                 SUM(CASE WHEN r.final_decision = 'APPROVED' THEN 1 ELSE 0 END) as approved,
                 SUM(CASE WHEN r.final_decision = 'DENIED' THEN 1 ELSE 0 END) as denied,
                 SUM(CASE WHEN r.final_decision = 'REDUCED' THEN 1 ELSE 0 END) as reduced
               FROM signal_traces s
               LEFT JOIN risk_check_traces r ON s.trace_id = r.trace_id
               WHERE s.timestamp_ms >= ? AND s.timestamp_ms <= ?
               GROUP BY s.strategy_name
               ORDER BY total_signals DESC"""

    try:
        cursor = store._conn.execute(query, (start_ms, end_ms))
        strategies = []
        for row in cursor:
            total = row[1]
            approved = row[2] or 0
            denied = row[3] or 0
            reduced = row[4] or 0
            strategies.append({
                "strategy_name": row[0],
                "total_signals": total,
                "approved": approved,
                "denied": denied,
                "reduced": reduced,
                "approval_rate": round(approved / total * 100, 1) if total > 0 else 0.0,
            })
    except Exception:
        strategies = []

    return ok(data={"strategies": strategies})
