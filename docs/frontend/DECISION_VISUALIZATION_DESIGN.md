# Z-Trade 实时决策可视化组件架构设计

## 1. 概述

本文档定义Z-Trade交易系统前端实时决策可视化的完整架构，基于Vue3 + TypeScript + Pinia技术栈。

### 1.1 决策链路回顾

```
┌─────────────┐    ┌─────────────────┐    ┌─────────────┐    ┌─────────────┐
│ SignalEvent │───▶│ RiskDecisionEvt │───▶│ OrderIntent │───▶│   Bracket   │
│   信号生成   │    │    风控检查      │    │   订单执行   │    │   TP/SL     │
└─────────────┘    └─────────────────┘    └─────────────┘    └─────────────┘
       │                    │                   │                  │
       ▼                    ▼                   ▼                  ▼
  SignalTrace         RiskCheckTrace      OrderIntent       BracketStatus
  (信号溯源)           (风控检查明细)       (订单意图)          (止盈止损状态)
```

### 1.2 设计目标

- **实时性**: WebSocket推送，延迟 < 500ms
- **可追溯**: 完整决策链路可视化
- **高性能**: 支持1000+信号/小时的流畅渲染
- **可扩展**: 组件化设计，易于添加新视图

---

## 2. 组件架构图

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                        TradingDashboard (交易监控面板)                        │
├─────────────────────────────────────────────────────────────────────────────┤
│  ┌─────────────────┐  ┌─────────────────┐  ┌─────────────────┐             │
│  │  SystemStatus   │  │ ActiveSignals   │  │  RecentDecisions │             │
│  │   系统状态指示器  │  │   活跃信号卡片   │  │   最近决策列表   │             │
│  └─────────────────┘  └─────────────────┘  └─────────────────┘             │
│  ┌───────────────────────────────────────────────────────────────────────┐  │
│  │                    DecisionTimeline (决策时间轴)                       │  │
│  │  ┌─────────────┐    ┌─────────────────┐    ┌─────────────────────┐   │  │
│  │  │ SignalNode  │───▶│  RiskCheckNode  │───▶│   OrderIntentNode   │   │  │
│  │  │  信号节点    │    │   风控检查节点   │    │    订单意图节点      │   │  │
│  │  └─────────────┘    └─────────────────┘    └─────────────────────┘   │  │
│  │         │                    │                      │                │  │
│  │         ▼                    ▼                      ▼                │  │
│  │  ┌────────────────────────────────────────────────────────────────┐  │  │
│  │  │              RuleCheckDetails (规则检查详情)                    │  │  │
│  │  │  [PASS] R1: 单日亏损检查  [REJECT] R5: 保证金检查  [PASS] R3...  │  │  │
│  │  └────────────────────────────────────────────────────────────────┘  │  │
│  └───────────────────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 3. 数据模型设计

### 3.1 核心类型定义

```typescript
// types/decision.ts

// ==================== 基础类型 ====================

export type SignalDirection = 'LONG' | 'SHORT' | 'EXIT';
export type RiskDecision = 'APPROVED' | 'DENIED' | 'REDUCED';
export type IntentStatus =
  | 'PENDING' | 'APPROVED' | 'SUBMITTING' | 'SUBMITTED'
  | 'PARTIAL_FILLED' | 'FILLED' | 'CANCELLED' | 'REJECTED' | 'EXPIRED';
export type RuleOutcome = 'PASS' | 'REJECT' | 'REDUCE' | 'ALERT' | 'SKIPPED';
export type SystemState = 'RUNNING' | 'HALTED' | 'DEGRADED' | 'STOPPED';

// ==================== Signal (信号) ====================

export interface ConditionMet {
  condition_id: string;
  condition_name: string;
  description: string;
  values: Record<string, any>;
  importance: 'critical' | 'major' | 'minor';
}

export interface MarketSnapshot {
  timestamp_ms: number;
  symbol: string;
  current_price: string;
  bid_price: string;
  ask_price: string;
  candles: Record<string, CandleSnapshot>;
  indicators: Record<string, any>;
  volume_24h?: string;
  volatility_24h?: string;
}

export interface CandleSnapshot {
  interval: string;
  open_time_ms: number;
  open: string;
  high: string;
  low: string;
  close: string;
  volume: string;
}

export interface SignalTrace {
  trace_id: string;
  timestamp_ms: number;
  source: 'INTERNAL' | 'EXTERNAL';
  strategy_name: string;
  symbol: string;
  direction: SignalDirection;
  market_snapshot: MarketSnapshot;
  decision_conditions: ConditionMet[];
  strategy_params: Record<string, any>;
  reason_text?: string;
}

// ==================== Risk Check (风控检查) ====================

export interface RuleCheckDetail {
  rule_id: string;
  rule_name: string;
  outcome: RuleOutcome;
  threshold_value?: string;
  current_value?: string;
  calculation_details: Record<string, any>;
  action_taken: 'none' | 'reduced' | 'rejected' | 'alerted';
  original_qty?: string;
  adjusted_qty?: string;
  percentage?: number;  // 当前值占阈值的百分比
  severity: 'info' | 'warning' | 'danger';
}

export interface RiskCheckTrace {
  trace_id: string;
  final_decision: RiskDecision;
  final_quantity: string;
  original_quantity: string;
  rule_checks: RuleCheckDetail[];
  reject_reason?: string;
  triggered_rules: string[];
  risk_snapshot?: Record<string, any>;
  suggestions: string[];
  check_start_ms: number;
  check_end_ms: number;
  check_duration_ms: number;
}

// ==================== Order Intent (订单意图) ====================

export interface StatusTransition {
  from_status: string;
  to_status: string;
  timestamp_ms: number;
  actor: 'system' | 'user' | 'exchange' | 'risk_engine';
  reason?: string;
}

export interface OrderIntent {
  intent_id: string;
  signal_id: string;
  trace_id?: string;
  exchange: string;
  symbol: string;
  direction: SignalDirection;
  action: 'OPEN' | 'CLOSE' | 'MODIFY';
  requested_qty: string;
  approved_qty: string;
  filled_qty: string;
  entry_price?: string;
  stop_loss?: string;
  take_profit?: string;
  status: IntentStatus;
  status_history: StatusTransition[];
  parent_order_id?: string;
  tp_order_id?: string;
  sl_order_id?: string;
  created_at_ms: number;
  updated_at_ms: number;
}

// ==================== Bracket (止盈止损) ====================

export interface BracketStatus {
  parent_order_id: string;
  tp_order_id?: string;
  sl_order_id?: string;
  tp_price?: string;
  sl_price?: string;
  tp_status?: string;
  sl_status?: string;
  triggered_order?: 'TP' | 'SL';
  current_distance_tp_pct?: number;
  current_distance_sl_pct?: number;
  updated_at_ms: number;
}

// ==================== Full Trace (完整链路) ====================

export interface FullDecisionTrace {
  signal_trace?: SignalTrace;
  risk_check_trace?: RiskCheckTrace;
  order_intent?: OrderIntent;
  bracket_status?: BracketStatus;
  final_status: string;
}

// ==================== 决策摘要 ====================

export interface SignalSummary {
  trace_id: string;
  timestamp_ms: number;
  symbol: string;
  strategy_name: string;
  direction: SignalDirection;
  source: string;
  decision?: RiskDecision;
  intent_status?: IntentStatus;
}
```

### 3.2 WebSocket 消息类型

```typescript
// types/websocket.ts

export type WSMessageType = 'snapshot' | 'event' | 'pong';
export type WSEventType =
  | 'signal_new'      // 新信号生成
  | 'signal_update'   // 信号状态更新
  | 'risk_check'      // 风控检查结果
  | 'intent_update'   // 订单意图更新
  | 'bracket_update'  // TP/SL状态更新
  | 'alert'           // 系统告警
  | 'state_change';   // 系统状态变更

export interface WSMessage {
  type: WSMessageType;
  ts: number;
  data?: any;
  event_type?: WSEventType;
}

export interface SnapshotData {
  nodes: NodeStatus[];
  positions: PositionData[];
  portfolio: PortfolioData;
}

export interface NodeStatus {
  node_id: string;
  exchange: string;
  mode: 'live' | 'paper';
  state: SystemState;
  connections: ConnectionSnapshot;
  heartbeat_ago_s: number | null;
  symbols: string[];
  uptime_s: number | null;
  risk_state: string;
  active_positions: number;
  pending_alerts: number;
}

export interface ConnectionSnapshot {
  market_ws: string;
  private_ws: string;
  redis: string;
}

export interface PositionData {
  position_id: string;
  instrument_id: string;
  strategy_id: string;
  side: 'LONG' | 'SHORT';
  quantity: string;
  avg_entry_price: string;
  current_price?: string;
  unrealized_pnl: string;
  bracket?: {
    tp_price?: string;
    tp_status?: string;
    sl_price?: string;
    sl_order_id?: string;
    sl_status?: string;
  };
}

export interface PortfolioData {
  total_equity: string;
  unrealized_pnl: string;
  realized_pnl_today: string;
  positions_count: number;
  margin_usage_pct: string;
  daily_pnl_pct: string;
}
```

---

## 4. Pinia Store 设计

### 4.1 Store 架构

```
stores/
├── decision/              # 决策相关状态
│   ├── index.ts          # 主入口，导出所有模块
│   ├── signalStore.ts    # 信号状态管理
│   ├── riskStore.ts      # 风控状态管理
│   └── intentStore.ts    # 订单意图管理
├── websocket/
│   └── index.ts          # WebSocket连接管理
└── dashboard/
    └── index.ts          # 面板级状态
```

### 4.2 WebSocket Store

```typescript
// stores/websocket/index.ts

import { defineStore } from 'pinia';
import { ref, computed } from 'vue';
import type { WSMessage, WSEventType, SnapshotData } from '@/types/websocket';

export const useWebSocketStore = defineStore('websocket', () => {
  // ========== State ==========
  const ws = ref<WebSocket | null>(null);
  const isConnected = ref(false);
  const lastPingAt = ref<number>(0);
  const reconnectAttempts = ref(0);
  const maxReconnectAttempts = 5;

  // 消息队列（用于断线时缓存）
  const messageQueue = ref<WSMessage[]>([]);

  // 最新快照
  const latestSnapshot = ref<SnapshotData | null>(null);
  const lastSnapshotAt = ref<number>(0);

  // ========== Getters ==========
  const connectionStatus = computed(() => {
    if (isConnected.value) return 'connected';
    if (reconnectAttempts.value > 0) return 'reconnecting';
    return 'disconnected';
  });

  const latencyMs = computed(() => {
    if (!lastPingAt.value) return null;
    return Date.now() - lastPingAt.value;
  });

  // ========== Actions ==========

  function connect(url: string) {
    if (ws.value?.readyState === WebSocket.OPEN) return;

    ws.value = new WebSocket(url);

    ws.value.onopen = () => {
      isConnected.value = true;
      reconnectAttempts.value = 0;
      // 发送缓存的消息
      flushMessageQueue();
    };

    ws.value.onmessage = (event) => {
      const message: WSMessage = JSON.parse(event.data);
      handleMessage(message);
    };

    ws.value.onclose = () => {
      isConnected.value = false;
      attemptReconnect(url);
    };

    ws.value.onerror = (error) => {
      console.error('WebSocket error:', error);
    };
  }

  function disconnect() {
    ws.value?.close();
    ws.value = null;
    isConnected.value = false;
  }

  function send(message: object) {
    const data = JSON.stringify(message);
    if (ws.value?.readyState === WebSocket.OPEN) {
      ws.value.send(data);
    } else {
      messageQueue.value.push(message as WSMessage);
    }
  }

  function ping() {
    send({ type: 'ping', ts: Date.now() });
    lastPingAt.value = Date.now();
  }

  // 私有方法
  function handleMessage(message: WSMessage) {
    switch (message.type) {
      case 'snapshot':
        latestSnapshot.value = message.data as SnapshotData;
        lastSnapshotAt.value = message.ts;
        break;
      case 'event':
        handleEvent(message.event_type!, message.data);
        break;
      case 'pong':
        // 计算延迟
        break;
    }
  }

  function handleEvent(eventType: WSEventType, data: any) {
    // 分发到各个store处理
    const event = { type: eventType, data, ts: Date.now() };
    // 使用 mitt 或类似事件总线分发
    emitter.emit('ws:event', event);
  }

  function flushMessageQueue() {
    while (messageQueue.value.length > 0) {
      const msg = messageQueue.value.shift();
      if (msg) send(msg);
    }
  }

  function attemptReconnect(url: string) {
    if (reconnectAttempts.value >= maxReconnectAttempts) {
      console.error('Max reconnect attempts reached');
      return;
    }

    const delay = Math.min(1000 * Math.pow(2, reconnectAttempts.value), 30000);
    reconnectAttempts.value++;

    setTimeout(() => connect(url), delay);
  }

  return {
    isConnected,
    connectionStatus,
    latestSnapshot,
    lastSnapshotAt,
    latencyMs,
    connect,
    disconnect,
    send,
    ping,
  };
});
```

### 4.3 Decision Store

```typescript
// stores/decision/index.ts

import { defineStore } from 'pinia';
import { ref, computed } from 'vue';
import type {
  SignalSummary,
  FullDecisionTrace,
  SignalTrace,
  RiskCheckTrace,
  OrderIntent
} from '@/types/decision';
import { fetchSignalTraces, fetchFullTrace } from '@/api/decisions';

export const useDecisionStore = defineStore('decision', () => {
  // ========== State ==========

  // 信号列表（按时间倒序）
  const signals = ref<SignalSummary[]>([]);
  const signalsMap = ref<Map<string, SignalSummary>>(new Map());

  // 完整决策链路缓存
  const tracesMap = ref<Map<string, FullDecisionTrace>>(new Map());

  // 活跃信号（PENDING/APPROVED/SUBMITTED）
  const activeIntentIds = ref<Set<string>>(new Set());

  // 加载状态
  const isLoading = ref(false);
  const selectedTraceId = ref<string | null>(null);

  // ========== Getters ==========

  const recentSignals = computed(() => {
    return signals.value.slice(0, 50); // 最近50条
  });

  const activeSignals = computed(() => {
    return signals.value.filter(s => {
      const status = s.intent_status;
      return status && ['PENDING', 'APPROVED', 'SUBMITTING', 'SUBMITTED', 'PARTIAL_FILLED'].includes(status);
    });
  });

  const rejectedSignals = computed(() => {
    return signals.value.filter(s => s.decision === 'DENIED');
  });

  const selectedTrace = computed(() => {
    if (!selectedTraceId.value) return null;
    return tracesMap.value.get(selectedTraceId.value) || null;
  });

  const approvalRate = computed(() => {
    const total = signals.value.length;
    if (total === 0) return 0;
    const approved = signals.value.filter(s => s.decision === 'APPROVED').length;
    return Math.round((approved / total) * 100);
  });

  // ========== Actions ==========

  async function loadSignals(params?: {
    node_id?: string;
    start_ms?: number;
    end_ms?: number;
    limit?: number;
  }) {
    isLoading.value = true;
    try {
      const response = await fetchSignalTraces(params);
      const items = response.data.items as SignalSummary[];

      signals.value = items;
      items.forEach(item => {
        signalsMap.value.set(item.trace_id, item);
      });
    } finally {
      isLoading.value = false;
    }
  }

  async function loadFullTrace(traceId: string) {
    if (tracesMap.value.has(traceId)) {
      selectedTraceId.value = traceId;
      return tracesMap.value.get(traceId)!;
    }

    const response = await fetchFullTrace(traceId);
    const trace = response.data as FullDecisionTrace;
    tracesMap.value.set(traceId, trace);
    selectedTraceId.value = traceId;
    return trace;
  }

  // WebSocket 事件处理
  function handleSignalNew(data: SignalTrace) {
    const summary: SignalSummary = {
      trace_id: data.trace_id,
      timestamp_ms: data.timestamp_ms,
      symbol: data.symbol,
      strategy_name: data.strategy_name,
      direction: data.direction,
      source: data.source,
    };

    signals.value.unshift(summary);
    signalsMap.value.set(summary.trace_id, summary);

    // 限制列表大小
    if (signals.value.length > 500) {
      const removed = signals.value.pop();
      if (removed) signalsMap.value.delete(removed.trace_id);
    }
  }

  function handleRiskCheck(data: { trace_id: string; decision: string }) {
    const signal = signalsMap.value.get(data.trace_id);
    if (signal) {
      signal.decision = data.decision as any;
    }
  }

  function handleIntentUpdate(data: OrderIntent) {
    const signal = signalsMap.value.get(data.signal_id);
    if (signal) {
      signal.intent_status = data.status;
    }

    // 更新活跃集合
    if (data.status === 'FILLED' || data.status === 'CANCELLED' || data.status === 'REJECTED') {
      activeIntentIds.value.delete(data.intent_id);
    } else {
      activeIntentIds.value.add(data.intent_id);
    }

    // 更新缓存的trace
    const trace = tracesMap.value.get(data.signal_id);
    if (trace) {
      trace.order_intent = data;
    }
  }

  function selectTrace(traceId: string | null) {
    selectedTraceId.value = traceId;
  }

  function clear() {
    signals.value = [];
    signalsMap.value.clear();
    tracesMap.value.clear();
    activeIntentIds.value.clear();
    selectedTraceId.value = null;
  }

  return {
    signals,
    isLoading,
    selectedTraceId,
    recentSignals,
    activeSignals,
    rejectedSignals,
    selectedTrace,
    approvalRate,
    loadSignals,
    loadFullTrace,
    handleSignalNew,
    handleRiskCheck,
    handleIntentUpdate,
    selectTrace,
    clear,
  };
});
```

---

## 5. 组件设计

### 5.1 决策时间轴组件 (DecisionTimeline)

```vue
<!-- components/decision/DecisionTimeline.vue -->
<template>
  <div class="decision-timeline">
    <!-- 时间轴主体 -->
    <div class="timeline-track">
      <!-- 信号节点 -->
      <SignalNode
        :data="trace.signal_trace"
        :is-active="currentStage === 'signal'"
        @click="selectStage('signal')"
      />

      <!-- 连接线 -->
      <TimelineConnector
        :status="getConnectorStatus('signal', 'risk')"
      />

      <!-- 风控节点 -->
      <RiskCheckNode
        :data="trace.risk_check_trace"
        :is-active="currentStage === 'risk'"
        @click="selectStage('risk')"
      />

      <!-- 连接线 -->
      <TimelineConnector
        :status="getConnectorStatus('risk', 'order')"
      />

      <!-- 订单节点 -->
      <OrderIntentNode
        :data="trace.order_intent"
        :is-active="currentStage === 'order'"
        @click="selectStage('order')"
      />

      <!-- 连接线（如果有TP/SL） -->
      <TimelineConnector
        v-if="trace.bracket_status"
        :status="getConnectorStatus('order', 'bracket')"
      />

      <!-- TP/SL节点 -->
      <BracketNode
        v-if="trace.bracket_status"
        :data="trace.bracket_status"
        :is-active="currentStage === 'bracket'"
        @click="selectStage('bracket')"
      />
    </div>

    <!-- 详情面板 -->
    <div class="detail-panel">
      <Transition name="fade" mode="out-in">
        <SignalDetail
          v-if="currentStage === 'signal'"
          :data="trace.signal_trace"
        />
        <RiskCheckDetail
          v-else-if="currentStage === 'risk'"
          :data="trace.risk_check_trace"
        />
        <OrderIntentDetail
          v-else-if="currentStage === 'order'"
          :data="trace.order_intent"
        />
        <BracketDetail
          v-else-if="currentStage === 'bracket'"
          :data="trace.bracket_status"
        />
      </Transition>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, computed } from 'vue';
import type { FullDecisionTrace } from '@/types/decision';
import SignalNode from './SignalNode.vue';
import RiskCheckNode from './RiskCheckNode.vue';
import OrderIntentNode from './OrderIntentNode.vue';
import BracketNode from './BracketNode.vue';
import TimelineConnector from './TimelineConnector.vue';
import SignalDetail from './details/SignalDetail.vue';
import RiskCheckDetail from './details/RiskCheckDetail.vue';
import OrderIntentDetail from './details/OrderIntentDetail.vue';
import BracketDetail from './details/BracketDetail.vue';

interface Props {
  trace: FullDecisionTrace;
}

const props = defineProps<Props>();

type Stage = 'signal' | 'risk' | 'order' | 'bracket';

const currentStage = ref<Stage>('signal');

function selectStage(stage: Stage) {
  currentStage.value = stage;
}

function getConnectorStatus(from: Stage, to: Stage): 'pending' | 'active' | 'success' | 'error' {
  // 根据实际数据计算连接状态
  const stageOrder: Stage[] = ['signal', 'risk', 'order', 'bracket'];
  const fromIdx = stageOrder.indexOf(from);
  const toIdx = stageOrder.indexOf(to);
  const currentIdx = stageOrder.indexOf(currentStage.value);

  if (currentIdx < fromIdx) return 'pending';
  if (currentIdx === fromIdx) return 'active';

  // 检查是否有错误
  if (to === 'risk' && props.trace.risk_check_trace?.final_decision === 'DENIED') {
    return 'error';
  }

  return 'success';
}
</script>

<style scoped>
.decision-timeline {
  display: flex;
  flex-direction: column;
  gap: 24px;
}

.timeline-track {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 24px;
  background: var(--bg-secondary);
  border-radius: 12px;
}

.detail-panel {
  min-height: 300px;
  padding: 20px;
  background: var(--bg-primary);
  border: 1px solid var(--border-color);
  border-radius: 8px;
}

.fade-enter-active,
.fade-leave-active {
  transition: opacity 0.2s ease;
}

.fade-enter-from,
.fade-leave-to {
  opacity: 0;
}
</style>
```

### 5.2 风控检查详情组件

```vue
<!-- components/decision/details/RiskCheckDetail.vue -->
<template>
  <div class="risk-check-detail">
    <div class="header">
      <h3>风控检查详情</h3>
      <DecisionBadge :decision="data.final_decision" size="large" />
    </div>

    <!-- 检查耗时 -->
    <div class="duration-info">
      <IconClock class="icon" />
      <span>检查耗时: {{ formatDuration(data.check_duration_ms) }}</span>
      <span class="timestamp">
        {{ formatTime(data.check_start_ms) }} - {{ formatTime(data.check_end_ms) }}
      </span>
    </div>

    <!-- 数量变化 -->
    <div class="quantity-change" v-if="data.original_quantity !== data.final_quantity">
      <span class="label">数量调整:</span>
      <span class="original">{{ data.original_quantity }}</span>
      <IconArrowRight class="arrow" />
      <span class="final">{{ data.final_quantity }}</span>
    </div>

    <!-- 规则检查列表 -->
    <div class="rules-section">
      <h4>逐条规则检查</h4>
      <div class="rules-list">
        <RuleCheckItem
          v-for="rule in data.rule_checks"
          :key="rule.rule_id"
          :data="rule"
          :is-expanded="expandedRules.has(rule.rule_id)"
          @toggle="toggleRule(rule.rule_id)"
        />
      </div>
    </div>

    <!-- 拒绝原因 -->
    <div v-if="data.reject_reason" class="reject-reason">
      <Alert type="error" :message="data.reject_reason" />
    </div>

    <!-- 建议 -->
    <div v-if="data.suggestions.length > 0" class="suggestions">
      <h4>优化建议</h4>
      <ul>
        <li v-for="(suggestion, idx) in data.suggestions" :key="idx">
          {{ suggestion }}
        </li>
      </ul>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue';
import type { RiskCheckTrace } from '@/types/decision';
import DecisionBadge from '../shared/DecisionBadge.vue';
import RuleCheckItem from './RuleCheckItem.vue';

interface Props {
  data: RiskCheckTrace;
}

defineProps<Props>();

const expandedRules = ref<Set<string>>(new Set());

function toggleRule(ruleId: string) {
  if (expandedRules.value.has(ruleId)) {
    expandedRules.value.delete(ruleId);
  } else {
    expandedRules.value.add(ruleId);
  }
}

function formatDuration(ms: number): string {
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(2)}s`;
}

function formatTime(ms: number): string {
  return new Date(ms).toLocaleTimeString();
}
</script>
```

### 5.3 规则检查项组件

```vue
<!-- components/decision/details/RuleCheckItem.vue -->
<template>
  <div
    class="rule-check-item"
    :class="[`outcome-${data.outcome.toLowerCase()}`, { expanded: isExpanded }]"
    @click="$emit('toggle')"
  >
    <div class="rule-header">
      <OutcomeIcon :outcome="data.outcome" />
      <span class="rule-name">{{ data.rule_name }}</span>
      <span class="rule-id">{{ data.rule_id }}</span>

      <!-- 进度条显示阈值使用百分比 -->
      <div v-if="data.percentage !== undefined" class="usage-bar">
        <div
          class="usage-fill"
          :style="{ width: `${Math.min(data.percentage, 100)}%` }"
          :class="getUsageClass(data.percentage)"
        />
        <span class="usage-text">{{ data.percentage.toFixed(1) }}%</span>
      </div>

      <IconChevronDown class="expand-icon" :class="{ rotated: isExpanded }" />
    </div>

    <!-- 展开详情 -->
    <div v-if="isExpanded" class="rule-details">
      <div class="detail-row">
        <span class="label">阈值:</span>
        <span class="value">{{ data.threshold_value || '-' }}</span>
      </div>
      <div class="detail-row">
        <span class="label">当前值:</span>
        <span class="value">{{ data.current_value || '-' }}</span>
      </div>
      <div class="detail-row">
        <span class="label">动作:</span>
        <span class="value action">{{ formatAction(data.action_taken) }}</span>
      </div>

      <!-- 计算详情 -->
      <div v-if="Object.keys(data.calculation_details).length > 0" class="calc-details">
        <span class="label">计算详情:</span>
        <pre>{{ JSON.stringify(data.calculation_details, null, 2) }}</pre>
      </div>

      <!-- 数量调整 -->
      <div v-if="data.original_qty && data.adjusted_qty" class="qty-adjust">
        <span class="label">数量调整:</span>
        <span class="qty">{{ data.original_qty }} → {{ data.adjusted_qty }}</span>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import type { RuleCheckDetail } from '@/types/decision';

interface Props {
  data: RuleCheckDetail;
  isExpanded: boolean;
}

defineProps<Props>();
defineEmits<{
  toggle: [];
}>();

function getUsageClass(percentage: number): string {
  if (percentage >= 90) return 'danger';
  if (percentage >= 70) return 'warning';
  return 'success';
}

function formatAction(action: string): string {
  const map: Record<string, string> = {
    none: '无',
    reduced: '削减数量',
    rejected: '拒绝',
    alerted: '告警',
  };
  return map[action] || action;
}
</script>

<style scoped>
.rule-check-item {
  border: 1px solid var(--border-color);
  border-radius: 8px;
  margin-bottom: 8px;
  overflow: hidden;
  cursor: pointer;
  transition: all 0.2s;
}

.rule-check-item:hover {
  border-color: var(--primary-color);
}

.rule-header {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 16px;
  background: var(--bg-secondary);
}

.rule-name {
  font-weight: 500;
  flex: 1;
}

.rule-id {
  font-size: 12px;
  color: var(--text-secondary);
  font-family: monospace;
}

.usage-bar {
  width: 100px;
  height: 8px;
  background: var(--bg-tertiary);
  border-radius: 4px;
  position: relative;
  overflow: hidden;
}

.usage-fill {
  height: 100%;
  border-radius: 4px;
  transition: width 0.3s ease;
}

.usage-fill.success { background: var(--success-color); }
.usage-fill.warning { background: var(--warning-color); }
.usage-fill.danger { background: var(--danger-color); }

.usage-text {
  position: absolute;
  right: 0;
  top: -16px;
  font-size: 10px;
  color: var(--text-secondary);
}

.expand-icon {
  transition: transform 0.2s;
}

.expand-icon.rotated {
  transform: rotate(180deg);
}

.rule-details {
  padding: 16px;
  background: var(--bg-primary);
  border-top: 1px solid var(--border-color);
}

.detail-row {
  display: flex;
  gap: 12px;
  margin-bottom: 8px;
}

.detail-row .label {
  color: var(--text-secondary);
  width: 80px;
  flex-shrink: 0;
}

/* 结果状态样式 */
.outcome-pass { border-left: 3px solid var(--success-color); }
.outcome-reject { border-left: 3px solid var(--danger-color); }
.outcome-reduce { border-left: 3px solid var(--warning-color); }
.outcome-alert { border-left: 3px solid var(--info-color); }
</style>
```

### 5.4 实时监控面板

```vue
<!-- components/dashboard/TradingDashboard.vue -->
<template>
  <div class="trading-dashboard">
    <!-- 顶部状态栏 -->
    <DashboardHeader
      :node-status="nodeStatus"
      :connection-status="wsStore.connectionStatus"
      :latency="wsStore.latencyMs"
    />

    <div class="dashboard-grid">
      <!-- 左侧：系统状态 -->
      <div class="panel system-panel">
        <h3>系统状态</h3>
        <SystemStatusCard
          v-for="node in snapshot?.nodes"
          :key="node.node_id"
          :data="node"
        />
      </div>

      <!-- 中间：活跃信号 -->
      <div class="panel signals-panel">
        <div class="panel-header">
          <h3>活跃信号</h3>
          <Badge :count="decisionStore.activeSignals.length" />
        </div>
        <SignalCardList
          :signals="decisionStore.activeSignals"
          @select="onSignalSelect"
        />
      </div>

      <!-- 右侧：最近决策 -->
      <div class="panel decisions-panel">
        <div class="panel-header">
          <h3>最近决策</h3>
          <div class="stats">
            <span class="approval-rate">通过率: {{ decisionStore.approvalRate }}%</span>
          </div>
        </div>
        <DecisionStream
          :signals="decisionStore.recentSignals.slice(0, 20)"
          @select="onSignalSelect"
        />
      </div>
    </div>

    <!-- 底部：决策时间轴详情 -->
    <div v-if="selectedTrace" class="timeline-panel">
      <div class="panel-header">
        <h3>决策详情</h3>
        <Button size="small" @click="closeDetail">关闭</Button>
      </div>
      <DecisionTimeline :trace="selectedTrace" />
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { useDecisionStore } from '@/stores/decision';
import { useWebSocketStore } from '@/stores/websocket';
import { emitter } from '@/utils/eventBus';
import type { FullDecisionTrace, NodeStatus } from '@/types';

import DashboardHeader from './DashboardHeader.vue';
import SystemStatusCard from './SystemStatusCard.vue';
import SignalCardList from './SignalCardList.vue';
import DecisionStream from './DecisionStream.vue';
import DecisionTimeline from '../decision/DecisionTimeline.vue';

const decisionStore = useDecisionStore();
const wsStore = useWebSocketStore();

const selectedTraceId = ref<string | null>(null);
const selectedTrace = computed(() => {
  if (!selectedTraceId.value) return null;
  return decisionStore.tracesMap.get(selectedTraceId.value) || null;
});

const snapshot = computed(() => wsStore.latestSnapshot);

const nodeStatus = computed(() => {
  return snapshot.value?.nodes[0]; // 主节点状态
});

// WebSocket 事件监听
let unsubscribe: (() => void) | null = null;

onMounted(() => {
  // 连接WebSocket
  wsStore.connect(import.meta.env.VITE_WS_URL || 'ws://localhost:8000/ws');

  // 加载初始数据
  decisionStore.loadSignals({ limit: 100 });

  // 监听WebSocket事件
  unsubscribe = emitter.on('ws:event', handleWSEvent);

  // 定时ping
  const pingInterval = setInterval(() => wsStore.ping(), 30000);

  onUnmounted(() => {
    clearInterval(pingInterval);
    unsubscribe?.();
    wsStore.disconnect();
  });
});

function handleWSEvent(event: { type: string; data: any }) {
  switch (event.type) {
    case 'signal_new':
      decisionStore.handleSignalNew(event.data);
      break;
    case 'risk_check':
      decisionStore.handleRiskCheck(event.data);
      break;
    case 'intent_update':
      decisionStore.handleIntentUpdate(event.data);
      break;
  }
}

async function onSignalSelect(traceId: string) {
  selectedTraceId.value = traceId;
  await decisionStore.loadFullTrace(traceId);
}

function closeDetail() {
  selectedTraceId.value = null;
}
</script>

<style scoped>
.trading-dashboard {
  display: flex;
  flex-direction: column;
  height: 100vh;
  padding: 16px;
  gap: 16px;
  background: var(--bg-primary);
}

.dashboard-grid {
  display: grid;
  grid-template-columns: 280px 1fr 320px;
  gap: 16px;
  flex: 1;
  min-height: 0;
}

.panel {
  background: var(--bg-secondary);
  border-radius: 12px;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  overflow: hidden;
}

.panel-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--border-color);
}

.panel-header h3 {
  font-size: 16px;
  font-weight: 600;
  margin: 0;
}

.system-panel {
  overflow-y: auto;
}

.signals-panel,
.decisions-panel {
  min-height: 0;
}

.timeline-panel {
  height: 400px;
  flex-shrink: 0;
}

.approval-rate {
  font-size: 14px;
  color: var(--success-color);
}

@media (max-width: 1200px) {
  .dashboard-grid {
    grid-template-columns: 1fr 1fr;
    grid-template-rows: auto auto;
  }

  .system-panel {
    grid-column: 1 / -1;
    flex-direction: row;
    overflow-x: auto;
  }
}
</style>
```

---

## 6. 增量更新策略

### 6.1 虚拟列表实现

```typescript
// composables/useVirtualList.ts
import { ref, computed, onMounted, onUnmounted } from 'vue';

interface UseVirtualListOptions<T> {
  items: Ref<T[]>;
  itemHeight: number;
  overscan?: number;
  containerHeight: number;
}

export function useVirtualList<T>(options: UseVirtualListOptions<T>) {
  const { items, itemHeight, overscan = 5, containerHeight } = options;

  const scrollTop = ref(0);

  // 可见范围
  const visibleRange = computed(() => {
    const start = Math.floor(scrollTop.value / itemHeight);
    const visibleCount = Math.ceil(containerHeight / itemHeight);

    return {
      start: Math.max(0, start - overscan),
      end: Math.min(items.value.length, start + visibleCount + overscan),
    };
  });

  // 可见项目
  const visibleItems = computed(() => {
    const { start, end } = visibleRange.value;
    return items.value.slice(start, end).map((item, index) => ({
      item,
      index: start + index,
      style: {
        position: 'absolute',
        top: `${(start + index) * itemHeight}px`,
        height: `${itemHeight}px`,
      },
    }));
  });

  // 总高度
  const totalHeight = computed(() => items.value.length * itemHeight);

  function onScroll(e: Event) {
    scrollTop.value = (e.target as HTMLElement).scrollTop;
  }

  return {
    visibleItems,
    totalHeight,
    onScroll,
  };
}
```

### 6.2 数据去重与合并

```typescript
// utils/signalMerge.ts
import type { SignalSummary } from '@/types/decision';

/**
 * 合并信号列表，处理重复和更新
 */
export function mergeSignals(
  existing: SignalSummary[],
  incoming: SignalSummary[]
): SignalSummary[] {
  const map = new Map(existing.map(s => [s.trace_id, s]));

  for (const signal of incoming) {
    const existingSignal = map.get(signal.trace_id);
    if (existingSignal) {
      // 更新现有信号
      Object.assign(existingSignal, signal);
    } else {
      // 添加新信号
      map.set(signal.trace_id, signal);
    }
  }

  // 按时间倒序排序
  return Array.from(map.values()).sort((a, b) =>
    b.timestamp_ms - a.timestamp_ms
  );
}

/**
 * 增量更新：只处理新增和变更
 */
export function incrementalUpdate(
  existing: SignalSummary[],
  updates: SignalSummary[]
): { merged: SignalSummary[]; added: number; updated: number } {
  const map = new Map(existing.map(s => [s.trace_id, s]));
  let added = 0;
  let updated = 0;

  for (const update of updates) {
    const existingSignal = map.get(update.trace_id);
    if (existingSignal) {
      // 检查是否有实质变更
      if (hasChanged(existingSignal, update)) {
        Object.assign(existingSignal, update);
        updated++;
      }
    } else {
      map.set(update.trace_id, update);
      added++;
    }
  }

  const merged = Array.from(map.values()).sort((a, b) =>
    b.timestamp_ms - a.timestamp_ms
  );

  return { merged, added, updated };
}

function hasChanged(a: SignalSummary, b: SignalSummary): boolean {
  return (
    a.decision !== b.decision ||
    a.intent_status !== b.intent_status
  );
}
```

---

## 7. API 封装

```typescript
// api/decisions.ts
import { request } from '@/utils/request';
import type {
  SignalSummary,
  FullDecisionTrace,
  RiskStats
} from '@/types/decision';
import type { ApiResponse, PaginatedResponse } from '@/types/api';

export interface ListSignalsParams {
  node_id?: string;
  start_ms?: number;
  end_ms?: number;
  symbol?: string;
  strategy?: string;
  source?: string;
  limit?: number;
  offset?: number;
}

export function fetchSignalTraces(params?: ListSignalsParams) {
  return request.get<PaginatedResponse<SignalSummary>>('/api/v1/decisions/traces', {
    params
  });
}

export function fetchSignalTrace(signalId: string) {
  return request.get<ApiResponse<SignalSummary>>(`/api/v1/decisions/traces/${signalId}`);
}

export function fetchFullTrace(signalId: string) {
  return request.get<ApiResponse<FullDecisionTrace>>(`/api/v1/decisions/traces/${signalId}/full`);
}

export function fetchRiskCheckTrace(traceId: string) {
  return request.get<ApiResponse<RiskCheckTrace>>(`/api/v1/decisions/risk-checks/${traceId}`);
}

export function fetchRiskStats(params?: {
  node_id?: string;
  start_ms?: number;
  end_ms?: number;
  exchange?: string;
}) {
  return request.get<ApiResponse<RiskStats>>('/api/v1/decisions/risk/stats', { params });
}

export function fetchDecisionTimeline(params?: {
  node_id?: string;
  granularity?: '1h' | '4h' | '1d';
  start_ms?: number;
  end_ms?: number;
}) {
  return request.get<ApiResponse<{
    granularity: string;
    buckets: Array<{
      timestamp_ms: number;
      approved: number;
      denied: number;
      reduced: number;
      total: number;
    }>;
  }>>('/api/v1/decisions/stats/timeline', { params });
}
```

---

## 8. 性能优化建议

### 8.1 渲染优化

1. **使用 `shallowRef` 存储大型对象**
   ```typescript
   const tracesMap = shallowRef(new Map()); // 避免深度响应式开销
   ```

2. **组件懒加载**
   ```typescript
   const DecisionTimeline = defineAsyncComponent(() =>
     import('./components/decision/DecisionTimeline.vue')
   );
   ```

3. **使用 `v-once` 渲染静态内容**
   ```vue
   <SignalNode v-once :data="signal" />
   ```

### 8.2 数据优化

1. **分页加载**: 初始加载50条，滚动到底部再加载更多
2. **WebSocket节流**: 高频事件（如价格更新）使用 500ms 节流
3. **LRU缓存**: 决策链路缓存最多100条，超出时淘汰最旧的

### 8.3 内存管理

```typescript
// composables/useMemoryCleanup.ts
import { onUnmounted } from 'vue';

export function useMemoryCleanup() {
  const cleanupFns: (() => void)[] = [];

  function onCleanup(fn: () => void) {
    cleanupFns.push(fn);
  }

  onUnmounted(() => {
    cleanupFns.forEach(fn => fn());
    cleanupFns.length = 0;
  });

  return { onCleanup };
}
```

---

## 9. 总结

本设计文档提供了完整的Z-Trade前端实时决策可视化方案：

### 核心组件
- **DecisionTimeline**: 展示完整决策链路的时间轴组件
- **RiskCheckDetail**: 风控规则检查结果可视化
- **TradingDashboard**: 实时监控面板

### 数据管理
- **WebSocket Store**: 连接管理、消息分发、断线重连
- **Decision Store**: 信号状态、决策链路、增量更新

### 关键技术点
1. 虚拟列表处理大量信号数据
2. 增量更新策略减少重渲染
3. 组件级缓存优化性能
4. 类型安全的WebSocket事件处理

### 后续扩展
- 添加决策链路回放功能
- 支持多节点对比视图
- 集成图表展示风险指标趋势
