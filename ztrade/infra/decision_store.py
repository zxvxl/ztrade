"""决策链路存储服务

提供 SignalTrace, RiskCheckTrace, OrderIntent 的持久化存储和查询。

Ref: docs/DECISION_TRACEABILITY_DESIGN.md §5
"""

from __future__ import annotations

import json
import logging
import sqlite3
import time
from dataclasses import asdict, is_dataclass
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from ztrade.core.decision_trace import (
    BracketOrderStatus,
    IntentStatus,
    MarketSnapshot,
    OrderIntent,
    RiskCheckTrace,
    SignalTrace,
    FullDecisionTrace,
)

logger = logging.getLogger(__name__)


class _DecimalEncoder(json.JSONEncoder):
    """JSON encoder that serializes Decimal as string."""

    def default(self, o: Any) -> Any:
        if isinstance(o, Decimal):
            return str(o)
        if isinstance(o, MarketSnapshot):
            return asdict(o)
        return super().default(o)


def _to_json(obj: Any) -> str:
    """将对象序列化为JSON"""
    if is_dataclass(obj) and not isinstance(obj, type):
        return json.dumps(asdict(obj), cls=_DecimalEncoder)
    return json.dumps(obj, cls=_DecimalEncoder)


def _from_json(json_str: str) -> Any:
    """从JSON反序列化"""
    return json.loads(json_str)


class DecisionStore:
    """决策链路存储服务
    
    存储和查询:
    - SignalTrace (信号溯源)
    - RiskCheckTrace (风控检查明细)
    - OrderIntent (订单意图)
    - BracketOrderStatus (TP/SL追踪)
    
    使用SQLite作为持久化存储，支持按时间、品种、策略等多维度查询。
    """

    def __init__(self, db_path: str = "data/decisions.db", node_id: str = "unknown") -> None:
        self._db_path = db_path
        self._node_id = node_id
        self._conn = sqlite3.connect(db_path, check_same_thread=False, timeout=5.0)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA mmap_size=67108864")
        self._conn.execute("PRAGMA wal_autocheckpoint=1000")
        self._ensure_tables()
        self._migrate_node_id()
        logger.info("DecisionStore initialized at %s (node_id=%s)", db_path, node_id)

    def _ensure_tables(self) -> None:
        """创建必要的表结构"""
        
        # 信号溯源表
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS signal_traces (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                node_id TEXT NOT NULL DEFAULT 'unknown',
                trace_id TEXT UNIQUE NOT NULL,
                timestamp_ms INTEGER NOT NULL,
                source TEXT NOT NULL,
                strategy_name TEXT NOT NULL,
                symbol TEXT NOT NULL,
                direction TEXT NOT NULL,
                market_snapshot TEXT NOT NULL,
                decision_conditions TEXT,
                strategy_params TEXT,
                reason_text TEXT,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # 风控检查记录表
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS risk_check_traces (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                node_id TEXT NOT NULL DEFAULT 'unknown',
                trace_id TEXT NOT NULL UNIQUE,
                final_decision TEXT NOT NULL,
                final_quantity TEXT NOT NULL,
                original_quantity TEXT NOT NULL,
                rule_checks TEXT NOT NULL,
                reject_reason TEXT,
                triggered_rules TEXT,
                risk_snapshot TEXT,
                suggestions TEXT,
                check_start_ms INTEGER NOT NULL,
                check_end_ms INTEGER NOT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (trace_id) REFERENCES signal_traces(trace_id)
            )
        """)
        
        # 订单意图表
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS order_intents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                node_id TEXT NOT NULL DEFAULT 'unknown',
                intent_id TEXT UNIQUE NOT NULL,
                signal_id TEXT NOT NULL,
                trace_id TEXT,
                exchange TEXT NOT NULL,
                symbol TEXT NOT NULL,
                direction TEXT NOT NULL,
                action TEXT NOT NULL,
                requested_qty TEXT NOT NULL,
                approved_qty TEXT NOT NULL,
                filled_qty TEXT DEFAULT '0',
                entry_price TEXT,
                stop_loss TEXT,
                take_profit TEXT,
                status TEXT NOT NULL,
                status_history TEXT,
                parent_order_id TEXT,
                tp_order_id TEXT,
                sl_order_id TEXT,
                created_at_ms INTEGER NOT NULL,
                updated_at_ms INTEGER NOT NULL,
                FOREIGN KEY (signal_id) REFERENCES signal_traces(trace_id)
            )
        """)
        
        # 告警历史表
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS alert_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                alert_id TEXT UNIQUE NOT NULL,
                timestamp_ms INTEGER NOT NULL,
                node_id TEXT NOT NULL DEFAULT 'unknown',
                alert_type TEXT NOT NULL,
                severity TEXT NOT NULL DEFAULT 'INFO',
                status TEXT NOT NULL DEFAULT 'active',
                message TEXT NOT NULL
            )
        """)

        # TP/SL追踪表
        self._conn.execute("""
            CREATE TABLE IF NOT EXISTS bracket_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                parent_order_id TEXT UNIQUE NOT NULL,
                tp_order_id TEXT,
                sl_order_id TEXT,
                tp_price TEXT,
                sl_price TEXT,
                tp_status TEXT,
                sl_status TEXT,
                triggered_order TEXT,
                trigger_snapshot TEXT,
                current_distance_tp_pct REAL,
                current_distance_sl_pct REAL,
                updated_at_ms INTEGER NOT NULL
            )
        """)
        
        # 创建索引
        self._conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_signal_traces_time 
            ON signal_traces(timestamp_ms)
        """)
        self._conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_signal_traces_symbol 
            ON signal_traces(symbol)
        """)
        self._conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_signal_traces_strategy 
            ON signal_traces(strategy_name)
        """)
        self._conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_intents_status 
            ON order_intents(status)
        """)
        self._conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_intents_symbol 
            ON order_intents(symbol)
        """)
        self._conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_intents_time 
            ON order_intents(created_at_ms)
        """)
        self._conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_risk_traces_time
            ON risk_check_traces(check_start_ms)
        """)
        self._conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_signal_traces_node_time
            ON signal_traces(node_id, timestamp_ms DESC)
        """)
        self._conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_intents_node_status
            ON order_intents(node_id, status)
        """)
        self._conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_alert_time
            ON alert_history(timestamp_ms DESC)
        """)
        self._conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_alert_node_type
            ON alert_history(node_id, alert_type)
        """)

        self._conn.commit()

    def _migrate_node_id(self) -> None:
        """Idempotent migration: add node_id column if missing."""
        for table in ("signal_traces", "risk_check_traces", "order_intents"):
            try:
                cols = [row[1] for row in self._conn.execute(f"PRAGMA table_info({table})")]
                if "node_id" not in cols:
                    self._conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN node_id TEXT NOT NULL DEFAULT 'unknown'"
                    )
                    logger.info("Added node_id column to %s", table)
            except Exception as e:
                logger.warning("Migration failed for %s: %s", table, e)
        self._conn.commit()

    # =========================================================================
    # SignalTrace 操作
    # =========================================================================

    def save_signal_trace(self, trace: SignalTrace, node_id: Optional[str] = None) -> bool:
        """保存信号溯源记录"""
        _nid = node_id or self._node_id
        try:
            self._conn.execute(
                """INSERT OR REPLACE INTO signal_traces
                   (node_id, trace_id, timestamp_ms, source, strategy_name, symbol, direction,
                    market_snapshot, decision_conditions, strategy_params, reason_text)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    _nid,
                    trace.trace_id,
                    trace.timestamp_ms,
                    trace.source,
                    trace.strategy_name,
                    trace.symbol,
                    trace.direction,
                    _to_json(trace.market_snapshot),
                    _to_json(trace.decision_conditions),
                    _to_json(trace.strategy_params),
                    trace.reason_text,
                ),
            )
            self._conn.commit()
            return True
        except Exception as e:
            logger.error("Failed to save SignalTrace: %s", e)
            return False

    def get_signal_trace(self, trace_id: str) -> Optional[SignalTrace]:
        """获取信号溯源记录"""
        cursor = self._conn.execute(
            "SELECT * FROM signal_traces WHERE trace_id = ?",
            (trace_id,)
        )
        row = cursor.fetchone()
        if not row:
            return None
        
        return SignalTrace(
            trace_id=row[2],
            timestamp_ms=row[3],
            source=row[4],
            strategy_name=row[5],
            symbol=row[6],
            direction=row[7],
            market_snapshot=MarketSnapshot(**_from_json(row[8])),
            decision_conditions=_from_json(row[9]) if row[9] else [],
            strategy_params=_from_json(row[10]) if row[10] else {},
            reason_text=row[11],
        )

    def list_signal_traces(
        self,
        start_ms: Optional[int] = None,
        end_ms: Optional[int] = None,
        symbol: Optional[str] = None,
        strategy_name: Optional[str] = None,
        source: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[SignalTrace]:
        """列表查询信号溯源记录"""
        conditions = []
        params = []
        
        if start_ms:
            conditions.append("timestamp_ms >= ?")
            params.append(start_ms)
        if end_ms:
            conditions.append("timestamp_ms <= ?")
            params.append(end_ms)
        if symbol:
            conditions.append("symbol = ?")
            params.append(symbol)
        if strategy_name:
            conditions.append("strategy_name = ?")
            params.append(strategy_name)
        if source:
            conditions.append("source = ?")
            params.append(source)
        
        where_clause = "WHERE " + " AND ".join(conditions) if conditions else ""
        
        cursor = self._conn.execute(
            f"""SELECT * FROM signal_traces {where_clause}
               ORDER BY timestamp_ms DESC LIMIT ? OFFSET ?""",
            (*params, limit, offset)
        )
        
        results = []
        for row in cursor:
            results.append(SignalTrace(
                trace_id=row[2],
                timestamp_ms=row[3],
                source=row[4],
                strategy_name=row[5],
                symbol=row[6],
                direction=row[7],
                market_snapshot=MarketSnapshot(**_from_json(row[8])),
                decision_conditions=_from_json(row[9]) if row[9] else [],
                strategy_params=_from_json(row[10]) if row[10] else {},
                reason_text=row[11],
            ))
        return results

    # =========================================================================
    # RiskCheckTrace 操作
    # =========================================================================

    def save_risk_check_trace(self, trace: RiskCheckTrace, node_id: Optional[str] = None) -> bool:
        """保存风控检查记录"""
        _nid = node_id or self._node_id
        try:
            self._conn.execute(
                """INSERT OR REPLACE INTO risk_check_traces
                   (node_id, trace_id, final_decision, final_quantity, original_quantity,
                    rule_checks, reject_reason, triggered_rules, risk_snapshot,
                    suggestions, check_start_ms, check_end_ms)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    _nid,
                    trace.trace_id,
                    trace.final_decision,
                    str(trace.final_quantity),
                    str(trace.original_quantity),
                    _to_json(trace.rule_checks),
                    trace.reject_reason,
                    _to_json(trace.triggered_rules),
                    _to_json(trace.risk_snapshot),
                    _to_json(trace.suggestions),
                    trace.check_start_ms,
                    trace.check_end_ms,
                ),
            )
            self._conn.commit()
            return True
        except Exception as e:
            logger.error("Failed to save RiskCheckTrace: %s", e)
            return False

    def get_risk_check_trace(self, trace_id: str) -> Optional[RiskCheckTrace]:
        """获取风控检查记录"""
        cursor = self._conn.execute(
            "SELECT * FROM risk_check_traces WHERE trace_id = ?",
            (trace_id,)
        )
        row = cursor.fetchone()
        if not row:
            return None
        
        return RiskCheckTrace(
            trace_id=row[2],
            final_decision=row[3],
            final_quantity=Decimal(row[4]),
            original_quantity=Decimal(row[5]),
            rule_checks=_from_json(row[6]),
            reject_reason=row[7],
            triggered_rules=_from_json(row[8]) if row[8] else [],
            risk_snapshot=_from_json(row[9]) if row[9] else None,
            suggestions=_from_json(row[10]) if row[10] else [],
            check_start_ms=row[11],
            check_end_ms=row[12],
        )

    def get_risk_stats(
        self,
        start_ms: int,
        end_ms: int,
        exchange: Optional[str] = None,
    ) -> Dict[str, Any]:
        """获取风控统计"""
        # 查询总览统计
        cursor = self._conn.execute(
            """SELECT final_decision, COUNT(*) FROM risk_check_traces
               WHERE check_start_ms >= ? AND check_start_ms <= ?
               GROUP BY final_decision""",
            (start_ms, end_ms)
        )
        decision_counts = {row[0]: row[1] for row in cursor}
        
        # 查询各规则触发次数
        cursor = self._conn.execute(
            """SELECT triggered_rules FROM risk_check_traces
               WHERE check_start_ms >= ? AND check_start_ms <= ?""",
            (start_ms, end_ms)
        )
        rule_trigger_counts: Dict[str, int] = {}
        for row in cursor:
            rules = _from_json(row[0]) if row[0] else []
            for rule in rules:
                rule_trigger_counts[rule] = rule_trigger_counts.get(rule, 0) + 1
        
        total = sum(decision_counts.values())
        return {
            "total_signals": total,
            "approved": decision_counts.get("APPROVED", 0),
            "denied": decision_counts.get("DENIED", 0),
            "reduced": decision_counts.get("REDUCED", 0),
            "approval_rate": decision_counts.get("APPROVED", 0) / total if total > 0 else 0,
            "denial_rate": decision_counts.get("DENIED", 0) / total if total > 0 else 0,
            "rule_trigger_counts": rule_trigger_counts,
        }

    # =========================================================================
    # OrderIntent 操作
    # =========================================================================

    def save_order_intent(self, intent: OrderIntent, node_id: Optional[str] = None) -> bool:
        """保存订单意图"""
        _nid = node_id or self._node_id
        try:
            self._conn.execute(
                """INSERT OR REPLACE INTO order_intents
                   (node_id, intent_id, signal_id, trace_id, exchange, symbol, direction, action,
                    requested_qty, approved_qty, filled_qty, entry_price, stop_loss, take_profit,
                    status, status_history, parent_order_id, tp_order_id, sl_order_id,
                    created_at_ms, updated_at_ms)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    _nid,
                    intent.intent_id,
                    intent.signal_id,
                    intent.trace_id,
                    intent.exchange,
                    intent.symbol,
                    intent.direction,
                    intent.action,
                    str(intent.requested_qty),
                    str(intent.approved_qty),
                    str(intent.filled_qty),
                    str(intent.entry_price) if intent.entry_price else None,
                    str(intent.stop_loss) if intent.stop_loss else None,
                    str(intent.take_profit) if intent.take_profit else None,
                    intent.status.value,
                    _to_json(intent.status_history),
                    intent.parent_order_id,
                    intent.tp_order_id,
                    intent.sl_order_id,
                    intent.created_at_ms,
                    intent.updated_at_ms,
                ),
            )
            self._conn.commit()
            return True
        except Exception as e:
            logger.error("Failed to save OrderIntent: %s", e)
            return False

    def get_order_intent(self, intent_id: str) -> Optional[OrderIntent]:
        """获取订单意图"""
        cursor = self._conn.execute(
            "SELECT * FROM order_intents WHERE intent_id = ?",
            (intent_id,)
        )
        row = cursor.fetchone()
        if not row:
            return None
        
        return self._row_to_intent(row)

    def get_order_intent_by_signal(self, signal_id: str) -> Optional[OrderIntent]:
        """通过信号ID获取订单意图"""
        cursor = self._conn.execute(
            "SELECT * FROM order_intents WHERE signal_id = ?",
            (signal_id,)
        )
        row = cursor.fetchone()
        if not row:
            return None
        
        return self._row_to_intent(row)

    def list_order_intents(
        self,
        status: Optional[IntentStatus] = None,
        symbol: Optional[str] = None,
        exchange: Optional[str] = None,
        is_active: Optional[bool] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[OrderIntent]:
        """列表查询订单意图"""
        conditions = []
        params = []
        
        if status:
            conditions.append("status = ?")
            params.append(status.value)
        if symbol:
            conditions.append("symbol = ?")
            params.append(symbol)
        if exchange:
            conditions.append("exchange = ?")
            params.append(exchange)
        if is_active is not None:
            active_statuses = ['PENDING', 'APPROVED', 'SUBMITTING', 'SUBMITTED', 'PARTIAL_FILLED']
            if is_active:
                placeholders = ','.join(['?' for _ in active_statuses])
                conditions.append(f"status IN ({placeholders})")
                params.extend(active_statuses)
            else:
                placeholders = ','.join(['?' for _ in active_statuses])
                conditions.append(f"status NOT IN ({placeholders})")
                params.extend(active_statuses)
        
        where_clause = "WHERE " + " AND ".join(conditions) if conditions else ""
        
        cursor = self._conn.execute(
            f"""SELECT * FROM order_intents {where_clause}
               ORDER BY created_at_ms DESC LIMIT ? OFFSET ?""",
            (*params, limit, offset)
        )
        
        return [self._row_to_intent(row) for row in cursor]

    def _row_to_intent(self, row: sqlite3.Row) -> OrderIntent:
        """将数据库行转换为OrderIntent对象"""
        from ztrade.core.decision_trace import StatusTransition

        status_history = []
        if row[16]:
            for h in _from_json(row[16]):
                status_history.append(StatusTransition(**h))

        return OrderIntent(
            intent_id=row[2],
            signal_id=row[3],
            trace_id=row[4],
            exchange=row[5],
            symbol=row[6],
            direction=row[7],
            action=row[8],
            requested_qty=Decimal(row[9]),
            approved_qty=Decimal(row[10]),
            filled_qty=Decimal(row[11]),
            entry_price=Decimal(row[12]) if row[12] else None,
            stop_loss=Decimal(row[13]) if row[13] else None,
            take_profit=Decimal(row[14]) if row[14] else None,
            status=IntentStatus(row[15]),
            status_history=status_history,
            parent_order_id=row[17],
            tp_order_id=row[18],
            sl_order_id=row[19],
            created_at_ms=row[20],
            updated_at_ms=row[21],
        )

    # =========================================================================
    # BracketOrder 操作
    # =========================================================================

    def save_bracket_status(self, status: BracketOrderStatus) -> bool:
        """保存TP/SL状态"""
        try:
            self._conn.execute(
                """INSERT OR REPLACE INTO bracket_orders 
                   (parent_order_id, tp_order_id, sl_order_id, tp_price, sl_price,
                    tp_status, sl_status, triggered_order, trigger_snapshot,
                    current_distance_tp_pct, current_distance_sl_pct, updated_at_ms)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    status.parent_order_id,
                    status.tp_order_id,
                    status.sl_order_id,
                    str(status.tp_price) if status.tp_price else None,
                    str(status.sl_price) if status.sl_price else None,
                    status.tp_status,
                    status.sl_status,
                    status.triggered_order,
                    _to_json(status.trigger_snapshot) if status.trigger_snapshot else None,
                    status.current_distance_tp_pct,
                    status.current_distance_sl_pct,
                    status.updated_at_ms,
                ),
            )
            self._conn.commit()
            return True
        except Exception as e:
            logger.error("Failed to save BracketOrderStatus: %s", e)
            return False

    def get_bracket_status(self, parent_order_id: str) -> Optional[BracketOrderStatus]:
        """获取TP/SL状态"""
        cursor = self._conn.execute(
            "SELECT * FROM bracket_orders WHERE parent_order_id = ?",
            (parent_order_id,)
        )
        row = cursor.fetchone()
        if not row:
            return None
        
        return BracketOrderStatus(
            parent_order_id=row[1],
            tp_order_id=row[2],
            sl_order_id=row[3],
            tp_price=Decimal(row[4]) if row[4] else None,
            sl_price=Decimal(row[5]) if row[5] else None,
            tp_status=row[6],
            sl_status=row[7],
            triggered_order=row[8],
            trigger_snapshot=_from_json(row[9]) if row[9] else None,
            current_distance_tp_pct=row[10],
            current_distance_sl_pct=row[11],
            updated_at_ms=row[12],
        )

    # =========================================================================
    # Full Trace 查询
    # =========================================================================

    def get_full_trace(self, signal_id: str) -> Optional[FullDecisionTrace]:
        """获取完整决策链路"""
        signal_trace = self.get_signal_trace(signal_id)
        if not signal_trace:
            return None
        
        risk_trace = self.get_risk_check_trace(signal_id)
        intent = self.get_order_intent_by_signal(signal_id)
        
        bracket_status = None
        if intent and intent.parent_order_id:
            bracket_status = self.get_bracket_status(intent.parent_order_id)
        
        return FullDecisionTrace(
            signal_trace=signal_trace,
            risk_check_trace=risk_trace,
            order_intent=intent,
            bracket_status=bracket_status,
        )

    # =========================================================================
    # Alert 操作
    # =========================================================================

    def save_alert(
        self,
        alert_id: str,
        node_id: str,
        alert_type: str,
        severity: str,
        message: str,
    ) -> None:
        """保存告警记录"""
        self._conn.execute(
            """INSERT OR REPLACE INTO alert_history
               (alert_id, timestamp_ms, node_id, alert_type, severity, status, message)
               VALUES (?, ?, ?, ?, ?, 'active', ?)""",
            (alert_id, int(time.time() * 1000), node_id, alert_type, severity, message),
        )
        self._conn.commit()

    def update_alert_status(self, alert_id: str, status: str) -> bool:
        """更新告警状态"""
        cursor = self._conn.execute(
            "UPDATE alert_history SET status = ? WHERE alert_id = ?",
            (status, alert_id),
        )
        self._conn.commit()
        return cursor.rowcount > 0

    def list_alerts(
        self,
        node_id: Optional[str] = None,
        alert_type: Optional[str] = None,
        severity: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """列表查询告警记录"""
        conditions: List[str] = []
        params: List[Any] = []

        if node_id:
            conditions.append("node_id = ?")
            params.append(node_id)
        if alert_type:
            conditions.append("alert_type = ?")
            params.append(alert_type)
        if severity:
            conditions.append("severity = ?")
            params.append(severity)
        if status:
            conditions.append("status = ?")
            params.append(status)

        where_clause = "WHERE " + " AND ".join(conditions) if conditions else ""

        cursor = self._conn.execute(
            f"""SELECT alert_id, timestamp_ms, node_id, alert_type, severity, status, message
                FROM alert_history {where_clause}
                ORDER BY timestamp_ms DESC LIMIT ? OFFSET ?""",
            (*params, limit, offset),
        )

        return [
            {
                "alert_id": row[0],
                "timestamp_ms": row[1],
                "node_id": row[2],
                "alert_type": row[3],
                "severity": row[4],
                "status": row[5],
                "message": row[6],
            }
            for row in cursor
        ]

    # =========================================================================
    # Readonly Connection & Utilities
    # =========================================================================

    def create_readonly_connection(self) -> sqlite3.Connection:
        """Create a readonly connection for WebAPI reads."""
        conn = sqlite3.connect(
            f"file:{self._db_path}?mode=ro", uri=True, check_same_thread=False
        )
        conn.execute("PRAGMA query_only=ON")
        return conn

    def cleanup_old_records(self, days: int = 90) -> int:
        """Delete records older than N days. Returns total deleted count."""
        cutoff_ms = int((time.time() - days * 86400) * 1000)
        total = 0
        for table, col in [
            ("signal_traces", "timestamp_ms"),
            ("risk_check_traces", "check_start_ms"),
            ("order_intents", "created_at_ms"),
            ("alert_history", "timestamp_ms"),
        ]:
            cursor = self._conn.execute(
                f"DELETE FROM {table} WHERE {col} < ?", (cutoff_ms,)
            )
            total += cursor.rowcount
        self._conn.commit()
        logger.info("Cleaned up %d records older than %d days", total, days)
        return total

    def backup_database(self, backup_path: str) -> None:
        """Backup database using sqlite3 backup API."""
        dst = sqlite3.connect(backup_path)
        try:
            self._conn.backup(dst)
            logger.info("Database backed up to %s", backup_path)
        finally:
            dst.close()

    def close(self) -> None:
        """关闭数据库连接"""
        self._conn.close()
        logger.info("DecisionStore closed")
