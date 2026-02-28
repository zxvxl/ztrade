"""EventBridge — 将TradingNode内部事件桥接到WebSocket

将MessageBus中的决策事件转换为WebSocket消息推送到前端。
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from ztrade.core.events.market import SignalEvent
from ztrade.core.events.risk import RiskDecisionEvent
from ztrade.core.events.order import OrderFilled, OrderRejected, OrderSubmitted
from ztrade.core.interfaces import IMessageBus

logger = logging.getLogger(__name__)


class EventBridge:
    """事件桥接器 — 将内部事件转换为WebSocket推送

    Args:
        bus: MessageBus实例，用于订阅内部事件
        broadcast_fn: WebSocket广播函数，接收(type, data)参数
    """

    def __init__(
        self,
        bus: IMessageBus,
        broadcast_fn: Optional[callable] = None,
    ) -> None:
        self._bus = bus
        self._broadcast = broadcast_fn
        self._subscribed = False

    def set_broadcast_fn(self, broadcast_fn: callable) -> None:
        """设置WebSocket广播函数（在WebAPI初始化后调用）"""
        self._broadcast = broadcast_fn

    def subscribe(self) -> None:
        """订阅MessageBus事件"""
        if self._subscribed:
            return

        # 订阅信号事件
        self._bus.subscribe("events.signal.*", self._on_signal)

        # 订阅风控决策事件
        self._bus.subscribe("events.risk_decision.*", self._on_risk_decision)

        # 订阅订单事件
        self._bus.subscribe("events.order.*", self._on_order_event)

        self._subscribed = True
        logger.info("EventBridge subscribed to MessageBus events")

    def _on_signal(self, event: SignalEvent) -> None:
        """处理信号生成事件"""
        if not self._broadcast:
            return

        data = {
            "trace_id": event.signal_id if hasattr(event, 'signal_id') else str(id(event)),
            "signal_id": event.signal_id if hasattr(event, 'signal_id') else None,
            "strategy_id": event.strategy_id,
            "instrument_id": event.instrument_id,
            "direction": event.signal_type.value if hasattr(event.signal_type, 'value') else str(event.signal_type),
            "ts_event": event.ts_event,
            "stop_loss": str(event.stop_loss) if event.stop_loss else None,
            "take_profit": str(event.take_profit) if event.take_profit else None,
            "quantity_hint": str(event.quantity_hint) if event.quantity_hint else None,
        }

        self._broadcast_event("signal_new", data)
        logger.debug("Broadcasted signal_new: %s %s", event.instrument_id, event.signal_type)

    def _on_risk_decision(self, event: RiskDecisionEvent) -> None:
        """处理风控决策事件"""
        if not self._broadcast:
            return

        decision_value = event.decision.value if hasattr(event.decision, 'value') else str(event.decision)

        data = {
            "trace_id": event.signal_event.signal_id if hasattr(event.signal_event, 'signal_id') else None,
            "signal_id": event.signal_event.signal_id if hasattr(event.signal_event, 'signal_id') else None,
            "decision": decision_value,  # APPROVED/DENIED/REDUCED
            "triggered_rules": list(event.triggered_rules) if event.triggered_rules else [],
            "original_quantity": str(event.original_quantity),
            "adjusted_quantity": str(event.adjusted_quantity),
            "reason": event.reason,
            "ts_event": event.ts_event,
        }

        self._broadcast_event("risk_check", data)
        logger.debug("Broadcasted risk_check: %s -> %s", event.signal_event.instrument_id, decision_value)

    def _on_order_event(self, event: Any) -> None:
        """处理订单相关事件"""
        if not self._broadcast:
            return

        event_type = None
        data = {}

        if isinstance(event, OrderFilled):
            event_type = "order_filled"
            data = {
                "client_order_id": event.client_order_id,
                "instrument_id": event.instrument_id,
                "side": event.order_side,
                "quantity": str(event.last_qty),
                "filled_qty": str(event.last_qty),
                "avg_price": str(event.last_px) if event.last_px else None,
                "commission": str(event.commission) if event.commission else None,
                "signal_id": event.signal_id,
                "ts_event": event.ts_event,
            }
        elif isinstance(event, OrderRejected):
            event_type = "order_rejected"
            data = {
                "client_order_id": event.client_order_id,
                "instrument_id": event.instrument_id,
                "reason": event.reason,
                "ts_event": event.ts_event,
            }
        elif isinstance(event, OrderSubmitted):
            event_type = "order_submitted"
            data = {
                "client_order_id": event.client_order_id,
                "instrument_id": event.instrument_id,
                "ts_event": event.ts_event,
            }

        if event_type:
            self._broadcast_event(event_type, data)
            logger.debug("Broadcasted %s: %s", event_type, data.get("client_order_id"))

    def _broadcast_event(self, event_type: str, data: dict) -> None:
        """广播事件到WebSocket"""
        if not self._broadcast:
            return

        try:
            message = {
                "type": "event",
                "event_type": event_type,
                "ts": int(__import__('time').time() * 1000),
                "data": data,
            }

            # 调用broadcast函数（可能是同步或异步）
            result = self._broadcast(message)

            # 如果是异步函数，在可用的事件循环中创建任务
            if asyncio.iscoroutine(result):
                try:
                    loop = asyncio.get_running_loop()
                    loop.create_task(result)
                except RuntimeError:
                    # 没有运行的事件循环，忽略
                    pass

        except Exception as e:
            logger.error("Failed to broadcast event %s: %s", event_type, e)


# 全局EventBridge实例（单例）
_bridge_instance: Optional[EventBridge] = None


def get_event_bridge() -> Optional[EventBridge]:
    """获取全局EventBridge实例"""
    return _bridge_instance


def set_event_bridge(bridge: EventBridge) -> None:
    """设置全局EventBridge实例"""
    global _bridge_instance
    _bridge_instance = bridge
