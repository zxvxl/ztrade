# 模块 ⑩ 前端应用层 — 可执行技术方案

**模块编号**: M10
**依赖**: M09(WebAPI 全部 48 API + WebSocket)
**被依赖**: 无（终端用户界面）
**预估工时**: 16-20h
**技术栈**: Vue 3.4 + TypeScript 5 + Vite 5 + Pinia + Vue Router + TailwindCSS
**涉及文件**: 约 70 个新建（完整前端项目）

---

## 1. 模块在系统中的位置

```
┌───────────────────────────────────────────────────────────────────┐
│                       浏览器 (Vue3 SPA)                           │
│                                                                   │
│  ┌─────────────────────────────────────────────────────────────┐  │
│  │                    M10 前端应用层                             │  │
│  │                                                             │  │
│  │  ┌──────────┐  ┌──────────────┐  ┌──────────────────────┐  │  │
│  │  │  Views   │  │  Components  │  │  Layouts             │  │  │
│  │  │ (7 页面) │  │ (10+ 公共)   │  │ (MainLayout+侧栏)   │  │  │
│  │  └────┬─────┘  └──────┬───────┘  └──────────┬───────────┘  │  │
│  │       │               │                     │               │  │
│  │  ┌────┴───────────────┴─────────────────────┴───────────┐  │  │
│  │  │              Composables + Stores                     │  │  │
│  │  │  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌─────────┐ │  │  │
│  │  │  │useWS     │ │usePolling│ │useNode   │ │useFormat│ │  │  │
│  │  │  │(连接管理) │ │(降级轮询)│ │Context   │ │(格式化) │ │  │  │
│  │  │  └────┬─────┘ └────┬─────┘ └────┬─────┘ └─────────┘ │  │  │
│  │  │       │            │            │                     │  │  │
│  │  │  ┌────┴────────────┴────────────┴─────────────────┐  │  │  │
│  │  │  │         Pinia Stores (8 个)                     │  │  │  │
│  │  │  │  node | ws | position | risk | alert |         │  │  │  │
│  │  │  │  decision | ai | auth                          │  │  │  │
│  │  │  └────────────────────┬───────────────────────────┘  │  │  │
│  │  │                       │                               │  │  │
│  │  │  ┌────────────────────┴───────────────────────────┐  │  │  │
│  │  │  │           API Client Layer (api/*.ts)           │  │  │  │
│  │  │  │  nodes | positions | risk | alerts | decisions  │  │  │  │
│  │  │  │  strategy | market | ai | audit | config        │  │  │  │
│  │  │  └────────────────────┬───────────────────────────┘  │  │  │
│  │  └───────────────────────┼───────────────────────────────┘  │  │
│  └──────────────────────────┼──────────────────────────────────┘  │
│                             │                                     │
└─────────────────────────────┼─────────────────────────────────────┘
                              │
                    ══════════╪═══════════════
                    ║         │              ║
                    ║   HTTP REST (48 API)   ║
                    ║   WebSocket (/ws)      ║
                    ║                        ║
                    ║    M09 WebAPI 层       ║
                    ═════════════════════════
```

**职责边界**:
- 渲染 7 个业务模块视图（运维监控、决策实验室、仓位管理、风险大脑、策略实验室、实时行情、AI 交易员）
- 管理 WebSocket 连接（含断线重连、两级降级）
- 管理全局状态（8 个 Pinia Store）
- 提供统一 API Client（错误处理、拦截器、认证）
- 格式化展示数据（价格、百分比、时间戳）

**不负责**:
- 业务逻辑计算（由后端负责）
- 数据持久化（后端 Redis / SQLite）
- 认证/鉴权逻辑（API Key 由后端校验）

---

## 2. 技术选型

| 技术 | 版本 | 用途 | 选择理由 |
|------|------|------|---------|
| Vue 3.4+ | 3.4 | 核心框架 | Composition API、`<script setup>`、性能优秀 |
| TypeScript | 5.x | 类型安全 | 与后端枚举/响应模型 1:1 对齐 |
| Vite | 5.x | 构建工具 | HMR 极快、开箱即用 |
| Pinia | 2.x | 状态管理 | 官方推荐、TS 原生支持、Composition API 风格 |
| Vue Router | 4.x | 路由 | 7 个模块路由 + 懒加载 |
| TailwindCSS | 3.x | 样式 | 实用优先、响应式、暗色主题 |
| ECharts | 5.x | K 线图表 | 交易系统标准、大数据量渲染 |
| dayjs | 2.x | 时间处理 | 轻量、链式 API |
| axios | 1.x | HTTP 请求 | 拦截器、取消请求 |

---

## 3. Vite 项目结构

```
web/
├── index.html
├── vite.config.ts
├── tsconfig.json
├── tsconfig.node.json
├── package.json
├── tailwind.config.ts
├── postcss.config.js
├── .env                              # VITE_API_BASE_URL, VITE_WS_URL
├── .env.development
├── .env.production
│
├── public/
│   └── favicon.ico
│
└── src/
    ├── main.ts                       # 应用入口
    ├── App.vue                       # 根组件
    │
    ├── types/                        # TypeScript 类型定义
    │   ├── index.ts                  # 统一导出
    │   ├── node.ts                   # NodeStatus, ConnectionSnapshot
    │   ├── position.ts              # PositionSnapshot, BracketInfo
    │   ├── risk.ts                  # RiskStatus, RuleStatus
    │   ├── decision.ts              # SignalTrace, RiskCheckTrace, OrderIntent
    │   ├── alert.ts                 # Alert, AlertType, AlertSeverity
    │   ├── strategy.ts              # StrategyInfo, StrategyStats
    │   ├── market.ts                # CandleData, SymbolInfo
    │   ├── ai.ts                    # AIAction, ChatMessage
    │   ├── audit.ts                 # AuditEntry
    │   ├── config.ts                # RiskConfig, ParamLimits
    │   ├── ws.ts                    # WSSnapshot, WSEvent
    │   └── api.ts                   # ApiResponse, PaginatedData
    │
    ├── router/
    │   └── index.ts                  # 7 个模块路由 (懒加载)
    │
    ├── stores/                       # Pinia Stores (8 个)
    │   ├── node.ts                   # 节点列表 + 选中节点
    │   ├── websocket.ts             # WS 连接 + snapshot 分发
    │   ├── position.ts              # 持仓列表 (来自 WS snapshot)
    │   ├── risk.ts                  # R1-R8 状态 + HALTED
    │   ├── alert.ts                 # 告警列表 + 未读计数
    │   ├── decision.ts              # 决策流水 (HTTP 按需加载)
    │   ├── ai.ts                    # AI 建议 + 聊天 + 巡检
    │   └── auth.ts                  # API Key + 登录状态
    │
    ├── composables/                  # 组合式函数 (4 个)
    │   ├── useWebSocket.ts          # WS 连接管理 + 断线重连
    │   ├── usePolling.ts            # HTTP 轮询 (降级用)
    │   ├── useNodeContext.ts        # 当前节点上下文 (exchange + mode)
    │   └── useFormat.ts             # 格式化工具 (价格/百分比/时间)
    │
    ├── api/                          # API Client (11 个模块)
    │   ├── client.ts                # axios 实例 + 拦截器
    │   ├── nodes.ts
    │   ├── positions.ts
    │   ├── decisions.ts
    │   ├── risk.ts
    │   ├── alerts.ts
    │   ├── strategy.ts
    │   ├── market.ts
    │   ├── ai.ts
    │   ├── config.ts
    │   └── audit.ts
    │
    ├── layouts/
    │   └── MainLayout.vue           # 侧栏 + 顶栏 + 内容区
    │
    ├── components/                   # 公共组件 (10 个)
    │   ├── NodeSelector.vue         # 节点选择器 (顶栏下拉)
    │   ├── AlertBanner.vue          # 告警横幅 (顶部固定)
    │   ├── SuggestionBar.vue        # AI 建议横幅
    │   ├── EmergencyBar.vue         # 紧急停止横幅
    │   ├── StatusDot.vue            # 状态圆点 (green/yellow/red/gray)
    │   ├── ProgressGauge.vue        # 进度仪表盘 (风控 usage_pct)
    │   ├── ConfirmDialog.vue        # 二次确认弹窗
    │   ├── DataTable.vue            # 通用数据表格 (分页/排序/筛选)
    │   ├── TimelineView.vue         # 时间线组件 (决策链路)
    │   └── ConnectionBanner.vue     # WS 连接状态横幅 (降级提示)
    │
    ├── views/                        # 业务视图 (9 个)
    │   ├── OpsMonitor.vue           # P0: 运维监控中枢
    │   ├── DecisionLab.vue          # P1: 决策信号实验室
    │   ├── PositionLife.vue         # P1: 仓位生命周期管理
    │   ├── RiskBrain.vue            # P0: 风险合规大脑
    │   ├── StrategyLab.vue          # P2: 策略实验室
    │   ├── MarketView.vue           # P2: 实时行情
    │   ├── AITrader.vue             # P1: AI 交易员 (建议+聊天+巡检)
    │   ├── BacktestView.vue         # P2: 回测
    │   └── AuditView.vue            # P2: 审计日志查看器
    │
    └── styles/
        ├── variables.css             # CSS 变量 (颜色/间距/字体)
        └── global.css                # 全局样式 + Tailwind 指令
```

---

## 4. TypeScript 类型定义

### 4.1 API 通用类型

```typescript
// types/api.ts

/** 统一 API 响应格式 (对应后端 response.py) */
export interface ApiResponse<T = unknown> {
  code: number
  message: string
  data: T | null
}

/** 分页数据 */
export interface PaginatedData<T> {
  total: number
  items: T[]
  limit: number
  offset: number
}

/** 分页请求参数 */
export interface PaginationParams {
  limit?: number
  offset?: number
}

/** 时间范围过滤 */
export interface TimeRangeParams {
  start_ms?: number
  end_ms?: number
}
```

### 4.2 节点类型

```typescript
// types/node.ts

export type NodeState = 'RUNNING' | 'STOPPED' | 'DEGRADED' | 'STARTING' | 'FAILED'
export type TradingMode = 'live' | 'paper'
export type RiskState = 'READY' | 'HALTED' | 'UNKNOWN'

export interface ConnectionSnapshot {
  market_ws: string
  private_ws: string
  redis: string
}

export interface NodeStatus {
  node_id: string              // "binance_live"
  exchange: string             // "binance"
  mode: TradingMode
  state: NodeState
  connections: ConnectionSnapshot
  heartbeat_ago_s: number | null
  symbols: string[]
  uptime_s: number | null
  risk_state: RiskState
  active_positions: number
  pending_alerts: number
}

export interface DataFreshness {
  symbol: string
  interval: string
  last_close_ms: number
  stale_seconds: number
  status: 'fresh' | 'stale' | 'critical'
}

export interface SystemResources {
  cpu_percent: number
  memory_percent: number
  memory_used_mb: number
  disk_percent: number
  ws_connections: number
  registered_nodes: number
}
```

### 4.3 持仓类型

```typescript
// types/position.ts

export type PositionSide = 'LONG' | 'SHORT'
export type BracketStatus = 'PENDING' | 'ACTIVE' | 'TRIGGERED' | 'FAILED' | 'CANCELED'
export type RiskLevel = 'low' | 'medium' | 'high' | 'critical'

export interface BracketInfo {
  tp_price: string | null
  tp_order_id: string | null
  tp_status: BracketStatus | null
  sl_price: string | null
  sl_order_id: string | null
  sl_status: BracketStatus | null
  distance_to_tp_pct: string | null
  distance_to_sl_pct: string | null
  risk_level: RiskLevel | null
}

export interface PositionSnapshot {
  position_id: string
  instrument_id: string
  strategy_id: string
  signal_id: string | null
  side: PositionSide
  quantity: string
  avg_entry_price: string
  current_price: string | null
  unrealized_pnl: string
  unrealized_pnl_pct: string | null
  bracket: BracketInfo | null
}

export interface PositionDetail extends PositionSnapshot {
  decision_trace: {
    signal: SignalSummary | null
    risk_check: RiskCheckSummary | null
    order_intent: OrderIntentSummary | null
  }
}

export interface PositionHistory {
  intent_id: string
  signal_id: string
  symbol: string
  direction: string
  action: string
  filled_qty: string
  entry_price: string | null
  exit_price: string | null
  close_reason: string | null
  created_at_ms: number
  closed_at_ms: number | null
}
```

### 4.4 风控类型

```typescript
// types/risk.ts

export type RulePhase = 1 | 2 | 3 | 4
export type RuleStatusValue = 'PASS' | 'WARN' | 'FAIL' | 'N/A'
export type RiskRuleId = 'R0' | 'R1' | 'R2' | 'R3' | 'R4' | 'R5' | 'R6' | 'R7' | 'R8'
export type EngineState = 'READY' | 'HALTED'

export interface RuleStatus {
  rule_id: RiskRuleId
  name: string
  phase: RulePhase
  status: RuleStatusValue
  usage_pct: number | null      // null for R8 (N/A)
  current_value: string | null
  threshold: string | null
  description: string | null
}

export interface RiskStatus {
  engine_state: EngineState
  halted_reason: string | null
  halted_since_ms: number | null
  auto_recovery_threshold_pct: number
  rules: RuleStatus[]
  daily_pnl_pct: number
  margin_usage_pct: number
}

export interface RiskHistoryEntry {
  trace_id: string
  decision: string
  triggered_rules: string[]
  symbol: string
  strategy_name: string
  check_start_ms: number
}
```

### 4.5 告警类型

```typescript
// types/alert.ts

export type AlertType = 'data_stale' | 'risk_trigger' | 'node_degraded' | 'order_failed' | 'system_error'
export type AlertSeverity = 'warning' | 'error' | 'critical'
export type AlertStatus = 'active' | 'acknowledged' | 'dismissed'

export interface Alert {
  alert_id: string
  timestamp_ms: number
  node_id: string
  type: AlertType
  severity: AlertSeverity
  message: string
  status: AlertStatus
  // 以下两个字段仅在 WS 推送时存在，HTTP 查询不包含
  context?: Record<string, unknown>
  suggested_action?: string
}
```

### 4.6 决策类型

```typescript
// types/decision.ts

export type DecisionResult = 'APPROVED' | 'DENIED' | 'REDUCED'
export type IntentStatus = 'CREATED' | 'RISK_CHECKING' | 'APPROVED' | 'DENIED' | 'SENDING' | 'SUBMITTED' | 'FILLED' | 'PARTIALLY_FILLED' | 'FAILED' | 'CLOSED'

export interface SignalSummary {
  trace_id: string
  timestamp_ms: number
  symbol: string
  strategy_name: string
  direction: string
  source: string
  decision: DecisionResult | null
  intent_status: IntentStatus | null
}

export interface RiskCheckSummary {
  trace_id: string
  final_decision: DecisionResult
  final_quantity: string
  original_quantity: string
  triggered_rules: string[]
  reject_reason: string | null
  check_duration_ms: number
}

export interface OrderIntentSummary {
  intent_id: string
  signal_id: string
  symbol: string
  direction: string
  action: string
  requested_qty: string
  approved_qty: string
  filled_qty: string
  status: IntentStatus
  created_at_ms: number
}

export interface DecisionTimeline {
  granularity: string
  buckets: Array<{
    timestamp_ms: number
    approved: number
    denied: number
    reduced: number
    total: number
  }>
}

export interface StrategyDecisionStats {
  strategy_name: string
  total_signals: number
  approved: number
  denied: number
  reduced: number
  approval_rate: number
  avg_reduction_pct: number
}
```

### 4.7 策略/行情/AI/审计类型

```typescript
// types/strategy.ts
export interface StrategyInfo {
  strategy_id: string
  class_name: string
  instruments: string[]
  params: Record<string, unknown>
  enabled: boolean
}

export interface StrategyStats {
  total_signals: number
  approved: number
  win_rate: number
  avg_pnl_pct: number
}

// types/market.ts
export interface CandleData {
  ts_open: number
  ts_close: number
  open: string
  high: string
  low: string
  close: string
  volume: string
}

// types/ai.ts
export type AITier = 1 | 2 | 3

export interface AIAction {
  action_id: string
  tier: AITier
  action_type: string
  reasoning: string
  created_at_ms: number
  expires_at_ms: number
  age_s: number
}

export interface ChatMessage {
  role: 'user' | 'assistant' | 'system'
  message: string
  timestamp_ms: number
  tool_calls?: unknown[]
}

export interface PatrolReport {
  timestamp_ms: number
  anomalies: unknown[]
  suggestions: unknown[]
  risk_assessment: string
}

// types/audit.ts
export type ActorType = 'user' | 'ai' | 'system'
export type AuditEventType = 'config_change' | 'command' | 'risk_override' | 'manual_close' | 'ai_suggestion' | 'ai_action'

export interface AuditEntry {
  timestamp_ms: number
  actor: string
  actor_type: ActorType
  event_type: AuditEventType
  node_id: string
  reason: string
  [key: string]: unknown    // 其他动态字段
}

// types/config.ts
export interface RiskConfig {
  max_daily_loss_pct: number
  single_risk_pct: number
  max_symbol_position_pct: number
  symbol_daily_loss_pct: number
  max_margin_utilization: number
  same_dir_exposure_pct: number
}

// types/ws.ts
export interface WSSnapshot {
  type: 'snapshot'
  ts: number
  data: {
    nodes: NodeStatus[]
    positions: PositionSnapshot[]
    portfolio: PortfolioSummary
  }
}

export interface WSEvent {
  type: 'event'
  event_type: 'alert' | 'ai_suggestion'
  ts: number
  node_id: string
  data: Record<string, unknown>
}

export interface PortfolioSummary {
  total_equity: string
  unrealized_pnl: string
  realized_pnl_today: string
  positions_count: number
  margin_usage_pct: string
  daily_pnl_pct: string
  pending_alerts_count: number
  pending_ai_suggestions_count: number
}
```

---

## 5. Router 设计

```typescript
// router/index.ts

import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'

const routes: RouteRecordRaw[] = [
  {
    path: '/',
    component: () => import('@/layouts/MainLayout.vue'),
    children: [
      {
        path: '',
        redirect: '/ops',
      },
      {
        path: 'ops',
        name: 'OpsMonitor',
        component: () => import('@/views/OpsMonitor.vue'),
        meta: { title: '运维监控', icon: 'monitor', priority: 'P0' },
      },
      {
        path: 'decisions',
        name: 'DecisionLab',
        component: () => import('@/views/DecisionLab.vue'),
        meta: { title: '决策实验室', icon: 'lab', priority: 'P1' },
      },
      {
        path: 'positions',
        name: 'PositionLife',
        component: () => import('@/views/PositionLife.vue'),
        meta: { title: '仓位管理', icon: 'position', priority: 'P1' },
      },
      {
        path: 'risk',
        name: 'RiskBrain',
        component: () => import('@/views/RiskBrain.vue'),
        meta: { title: '风险大脑', icon: 'shield', priority: 'P0' },
      },
      {
        path: 'strategy',
        name: 'StrategyLab',
        component: () => import('@/views/StrategyLab.vue'),
        meta: { title: '策略实验室', icon: 'strategy', priority: 'P2' },
      },
      {
        path: 'market',
        name: 'MarketView',
        component: () => import('@/views/MarketView.vue'),
        meta: { title: '实时行情', icon: 'chart', priority: 'P2' },
      },
      {
        path: 'ai',
        name: 'AITrader',
        component: () => import('@/views/AITrader.vue'),
        meta: { title: 'AI 交易员', icon: 'robot', priority: 'P1' },
      },
      {
        path: 'backtest',
        name: 'BacktestView',
        component: () => import('@/views/BacktestView.vue'),
        meta: { title: '回测', icon: 'history', priority: 'P2' },
      },
      {
        path: 'audit',
        name: 'AuditView',
        component: () => import('@/views/AuditView.vue'),
        meta: { title: '审计日志', icon: 'audit', priority: 'P2' },
      },
    ],
  },
]

export const router = createRouter({
  history: createWebHistory(),
  routes,
})
```

侧栏导航顺序（按优先级和逻辑分组）:

| # | 路径 | 名称 | 优先级 | 分组 |
|---|------|------|--------|------|
| 1 | /ops | 运维监控 | P0 | 监控 |
| 2 | /risk | 风险大脑 | P0 | 监控 |
| 3 | /positions | 仓位管理 | P1 | 交易 |
| 4 | /decisions | 决策实验室 | P1 | 交易 |
| 5 | /ai | AI 交易员 | P1 | 交易 |
| 6 | /strategy | 策略实验室 | P2 | 分析 |
| 7 | /market | 实时行情 | P2 | 分析 |
| 8 | /backtest | 回测 | P2 | 分析 |
| 9 | /audit | 审计日志 | P2 | 系统 |

---

## 6. Pinia Stores 设计

### 6.1 nodeStore — 节点管理

```typescript
// stores/node.ts

import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import type { NodeStatus, TradingMode } from '@/types'

export const useNodeStore = defineStore('node', () => {
  // ── State ──────────────────────────────────────────────
  const nodes = ref<NodeStatus[]>([])
  const selectedNodeId = ref<string>(
    localStorage.getItem('ztrade_selected_node') || 'binance_live'
  )

  // ── Getters ────────────────────────────────────────────
  const currentNode = computed(() =>
    nodes.value.find(n => n.node_id === selectedNodeId.value) || null
  )

  const currentExchange = computed(() =>
    currentNode.value?.exchange || 'binance'
  )

  const currentMode = computed<TradingMode>(() =>
    (currentNode.value?.mode as TradingMode) || 'live'
  )

  const isHalted = computed(() =>
    currentNode.value?.risk_state === 'HALTED'
  )

  const nodeOptions = computed(() =>
    nodes.value.map(n => ({
      label: `${n.exchange} (${n.mode})`,
      value: n.node_id,
      state: n.state,
      risk_state: n.risk_state,
    }))
  )

  // ── Actions ────────────────────────────────────────────
  function updateNodes(incoming: NodeStatus[]) {
    nodes.value = incoming
  }

  function selectNode(nodeId: string) {
    selectedNodeId.value = nodeId
    localStorage.setItem('ztrade_selected_node', nodeId)
  }

  return {
    nodes, selectedNodeId,
    currentNode, currentExchange, currentMode, isHalted, nodeOptions,
    updateNodes, selectNode,
  }
})
```

### 6.2 wsStore — WebSocket 连接 + 快照分发

```typescript
// stores/websocket.ts

import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import type { WSSnapshot, PortfolioSummary } from '@/types'
import { useNodeStore } from './node'
import { usePositionStore } from './position'
import { useAlertStore } from './alert'

export const useWSStore = defineStore('ws', () => {
  // ── State ──────────────────────────────────────────────
  const connected = ref(false)
  const lastSnapshot = ref<WSSnapshot | null>(null)
  const lastSnapshotTs = ref(0)
  const reconnectAttempts = ref(0)

  // ── Getters ────────────────────────────────────────────
  const portfolio = computed<PortfolioSummary | null>(() =>
    lastSnapshot.value?.data?.portfolio || null
  )

  const snapshotAge = computed(() => {
    if (!lastSnapshotTs.value) return Infinity
    return (Date.now() - lastSnapshotTs.value) / 1000
  })

  // ── Actions ────────────────────────────────────────────

  /**
   * 处理 WebSocket 消息。由 useWebSocket composable 调用。
   *
   * 消息类型:
   * - snapshot: 2s 定时快照，更新所有 Store
   * - event:alert: 实时告警，立即添加到 alertStore
   * - event:ai_suggestion: AI 建议，通知 aiStore
   * - pong: 心跳回复
   */
  function handleMessage(raw: string) {
    try {
      const msg = JSON.parse(raw)

      if (msg.type === 'snapshot') {
        lastSnapshot.value = msg
        lastSnapshotTs.value = msg.ts

        // 分发到各 Store
        useNodeStore().updateNodes(msg.data.nodes)
        usePositionStore().updatePositions(msg.data.positions)
      }
      else if (msg.type === 'event') {
        if (msg.event_type === 'alert') {
          useAlertStore().addAlert(msg.data)
        }
        else if (msg.event_type === 'ai_suggestion') {
          // AI 建议推送，由 aiStore 处理
          const { useAIStore } = await import('./ai')
          useAIStore().addSuggestion(msg.data)
        }
      }
      // pong 消息忽略（useWebSocket 内部处理）
    } catch (e) {
      console.error('[wsStore] Failed to parse message:', e)
    }
  }

  function setConnected(state: boolean) {
    connected.value = state
    if (state) reconnectAttempts.value = 0
  }

  function incrementReconnect() {
    reconnectAttempts.value++
  }

  return {
    connected, lastSnapshot, lastSnapshotTs, reconnectAttempts,
    portfolio, snapshotAge,
    handleMessage, setConnected, incrementReconnect,
  }
})
```

### 6.3 positionStore — 持仓管理

```typescript
// stores/position.ts

import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import type { PositionSnapshot } from '@/types'
import { useNodeStore } from './node'

export const usePositionStore = defineStore('position', () => {
  // ── State ──────────────────────────────────────────────
  const allPositions = ref<PositionSnapshot[]>([])

  // ── Getters ────────────────────────────────────────────

  /** 当前选中节点的持仓 */
  const positions = computed(() => {
    const nodeStore = useNodeStore()
    const nodeId = nodeStore.selectedNodeId
    // snapshot 中的 positions 不含 node_id，需要通过 strategy_id 前缀推断
    // 或者直接使用全部（单节点场景下等同）
    return allPositions.value
  })

  const totalUnrealizedPnl = computed(() =>
    positions.value.reduce((sum, p) => sum + parseFloat(p.unrealized_pnl || '0'), 0)
  )

  const positionCount = computed(() => positions.value.length)

  /** 风险最高的持仓（SL 距离最近） */
  const riskiestPosition = computed(() => {
    return positions.value
      .filter(p => p.bracket?.distance_to_sl_pct)
      .sort((a, b) => {
        const aD = parseFloat(a.bracket!.distance_to_sl_pct!.replace('%', ''))
        const bD = parseFloat(b.bracket!.distance_to_sl_pct!.replace('%', ''))
        return aD - bD
      })[0] || null
  })

  // ── Actions ────────────────────────────────────────────
  function updatePositions(incoming: PositionSnapshot[]) {
    allPositions.value = incoming
  }

  return {
    allPositions,
    positions, totalUnrealizedPnl, positionCount, riskiestPosition,
    updatePositions,
  }
})
```

### 6.4 riskStore — 风控状态

```typescript
// stores/risk.ts

import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import type { RiskStatus, RuleStatus } from '@/types'
import * as riskApi from '@/api/risk'
import { useNodeStore } from './node'

export const useRiskStore = defineStore('risk', () => {
  // ── State ──────────────────────────────────────────────
  const riskStatus = ref<RiskStatus | null>(null)
  const loading = ref(false)

  // ── Getters ────────────────────────────────────────────
  const rules = computed<RuleStatus[]>(() => riskStatus.value?.rules || [])
  const halted = computed(() => riskStatus.value?.engine_state === 'HALTED')
  const haltedReason = computed(() => riskStatus.value?.halted_reason || '')
  const dailyPnlPct = computed(() => riskStatus.value?.daily_pnl_pct || 0)
  const marginUsagePct = computed(() => riskStatus.value?.margin_usage_pct || 0)

  /** 风控规则颜色映射 */
  function ruleColor(usage_pct: number | null): string {
    if (usage_pct === null) return 'gray'   // R8 N/A
    if (usage_pct >= 100) return 'red'
    if (usage_pct >= 80) return 'orange'
    if (usage_pct >= 60) return 'yellow'
    return 'green'
  }

  /** 风险等级文字 */
  function ruleLabel(usage_pct: number | null): string {
    if (usage_pct === null) return 'N/A'
    if (usage_pct >= 100) return 'TRIGGERED'
    if (usage_pct >= 80) return 'DANGER'
    if (usage_pct >= 60) return 'WARNING'
    return 'NORMAL'
  }

  // ── Actions ────────────────────────────────────────────
  async function fetchRiskStatus() {
    const nodeStore = useNodeStore()
    loading.value = true
    try {
      riskStatus.value = await riskApi.getRiskStatus(
        nodeStore.currentExchange,
        nodeStore.currentMode,
      )
    } finally {
      loading.value = false
    }
  }

  return {
    riskStatus, loading,
    rules, halted, haltedReason, dailyPnlPct, marginUsagePct,
    ruleColor, ruleLabel,
    fetchRiskStatus,
  }
})
```

### 6.5 alertStore — 告警管理

```typescript
// stores/alert.ts

import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import type { Alert, AlertSeverity } from '@/types'
import * as alertApi from '@/api/alerts'

export const useAlertStore = defineStore('alert', () => {
  // ── State ──────────────────────────────────────────────
  const alerts = ref<Alert[]>([])
  const wsAlerts = ref<Alert[]>([])       // 来自 WS 推送的实时告警 (含 context)

  // ── Getters ────────────────────────────────────────────
  const activeAlerts = computed(() =>
    alerts.value.filter(a => a.status === 'active')
  )

  const unreadCount = computed(() => activeAlerts.value.length)

  const criticalAlerts = computed(() =>
    activeAlerts.value.filter(a => a.severity === 'critical')
  )

  /** 最近一条未确认的高优先级告警（用于 AlertBanner 显示） */
  const topAlert = computed(() =>
    criticalAlerts.value[0] || activeAlerts.value[0] || null
  )

  // ── Actions ────────────────────────────────────────────

  /** 从 WS event 添加告警（含 context + suggested_action） */
  function addAlert(data: Alert) {
    // 去重
    const exists = wsAlerts.value.find(a => a.alert_id === data.alert_id)
    if (!exists) {
      wsAlerts.value.unshift(data)
      // 限制内存中保留最近 200 条
      if (wsAlerts.value.length > 200) wsAlerts.value.pop()
    }
    // 同步到 alerts 列表
    const existsInMain = alerts.value.find(a => a.alert_id === data.alert_id)
    if (!existsInMain) {
      alerts.value.unshift(data)
    }
  }

  /** 从 HTTP API 加载告警列表 */
  async function fetchAlerts(params?: {
    node_id?: string
    type?: string
    severity?: string
    status?: string
    since_ms?: number
    limit?: number
    offset?: number
  }) {
    const result = await alertApi.listAlerts(params)
    alerts.value = result.items
    return result
  }

  async function ackAlert(alertId: string) {
    await alertApi.ackAlert(alertId)
    const alert = alerts.value.find(a => a.alert_id === alertId)
    if (alert) alert.status = 'acknowledged'
  }

  async function dismissAlert(alertId: string) {
    await alertApi.dismissAlert(alertId)
    const alert = alerts.value.find(a => a.alert_id === alertId)
    if (alert) alert.status = 'dismissed'
  }

  return {
    alerts, wsAlerts,
    activeAlerts, unreadCount, criticalAlerts, topAlert,
    addAlert, fetchAlerts, ackAlert, dismissAlert,
  }
})
```

### 6.6 decisionStore — 决策流水 (HTTP 按需)

```typescript
// stores/decision.ts

import { defineStore } from 'pinia'
import { ref } from 'vue'
import type { SignalSummary, DecisionTimeline, StrategyDecisionStats } from '@/types'
import * as decisionApi from '@/api/decisions'
import { useNodeStore } from './node'

export const useDecisionStore = defineStore('decision', () => {
  const traces = ref<SignalSummary[]>([])
  const total = ref(0)
  const timeline = ref<DecisionTimeline | null>(null)
  const strategyStats = ref<StrategyDecisionStats[]>([])
  const loading = ref(false)

  async function fetchTraces(params?: {
    symbol?: string
    strategy?: string
    start_ms?: number
    end_ms?: number
    limit?: number
    offset?: number
  }) {
    const nodeStore = useNodeStore()
    loading.value = true
    try {
      const result = await decisionApi.listTraces({
        node_id: nodeStore.selectedNodeId,
        ...params,
      })
      traces.value = result.items
      total.value = result.total
    } finally {
      loading.value = false
    }
  }

  async function fetchTimeline(granularity: string = '1h') {
    const nodeStore = useNodeStore()
    timeline.value = await decisionApi.getTimeline({
      node_id: nodeStore.selectedNodeId,
      granularity,
    })
  }

  async function fetchStrategyStats() {
    const nodeStore = useNodeStore()
    strategyStats.value = await decisionApi.getByStrategy({
      node_id: nodeStore.selectedNodeId,
    })
  }

  return {
    traces, total, timeline, strategyStats, loading,
    fetchTraces, fetchTimeline, fetchStrategyStats,
  }
})
```

### 6.7 aiStore — AI 交易员

```typescript
// stores/ai.ts

import { defineStore } from 'pinia'
import { ref, computed } from 'vue'
import type { AIAction, ChatMessage, PatrolReport } from '@/types'
import * as aiApi from '@/api/ai'
import { useNodeStore } from './node'

export const useAIStore = defineStore('ai', () => {
  const pendingActions = ref<AIAction[]>([])
  const chatMessages = ref<ChatMessage[]>([])
  const sessionId = ref<string | null>(null)
  const latestPatrol = ref<PatrolReport | null>(null)
  const chatLoading = ref(false)

  const pendingCount = computed(() => pendingActions.value.length)
  const hasPending = computed(() => pendingCount.value > 0)

  /** 从 WS event:ai_suggestion 添加建议 */
  function addSuggestion(data: AIAction) {
    const exists = pendingActions.value.find(a => a.action_id === data.action_id)
    if (!exists) {
      pendingActions.value.unshift(data)
    }
  }

  async function fetchPending() {
    const nodeStore = useNodeStore()
    pendingActions.value = await aiApi.getPending(
      nodeStore.currentExchange,
      nodeStore.currentMode,
    )
  }

  async function approveAction(actionId: string) {
    const nodeStore = useNodeStore()
    await aiApi.approveAction(nodeStore.currentExchange, actionId, nodeStore.currentMode)
    pendingActions.value = pendingActions.value.filter(a => a.action_id !== actionId)
  }

  async function rejectAction(actionId: string, reason: string) {
    const nodeStore = useNodeStore()
    await aiApi.rejectAction(nodeStore.currentExchange, actionId, reason, nodeStore.currentMode)
    pendingActions.value = pendingActions.value.filter(a => a.action_id !== actionId)
  }

  async function sendChat(message: string) {
    const nodeStore = useNodeStore()
    chatLoading.value = true
    try {
      chatMessages.value.push({
        role: 'user',
        message,
        timestamp_ms: Date.now(),
      })
      const reply = await aiApi.chat(
        nodeStore.currentExchange,
        message,
        sessionId.value,
        nodeStore.currentMode,
      )
      sessionId.value = reply.session_id
      chatMessages.value.push({
        role: 'assistant',
        message: reply.reply,
        timestamp_ms: Date.now(),
        tool_calls: reply.tool_calls,
      })
    } finally {
      chatLoading.value = false
    }
  }

  async function fetchPatrol() {
    const nodeStore = useNodeStore()
    latestPatrol.value = await aiApi.getLatestPatrol(
      nodeStore.currentExchange,
      nodeStore.currentMode,
    )
  }

  return {
    pendingActions, chatMessages, sessionId, latestPatrol, chatLoading,
    pendingCount, hasPending,
    addSuggestion, fetchPending, approveAction, rejectAction,
    sendChat, fetchPatrol,
  }
})
```

### 6.8 authStore — 认证

```typescript
// stores/auth.ts

import { defineStore } from 'pinia'
import { ref, computed } from 'vue'

export const useAuthStore = defineStore('auth', () => {
  const apiKey = ref(localStorage.getItem('ztrade_api_key') || '')

  const isAuthenticated = computed(() => apiKey.value.length > 0)

  function setApiKey(key: string) {
    apiKey.value = key
    localStorage.setItem('ztrade_api_key', key)
  }

  function clearApiKey() {
    apiKey.value = ''
    localStorage.removeItem('ztrade_api_key')
  }

  return { apiKey, isAuthenticated, setApiKey, clearApiKey }
})
```

---

## 7. Composables 设计

### 7.1 useWebSocket — WebSocket 连接管理

```typescript
// composables/useWebSocket.ts

import { ref, onMounted, onUnmounted, watch } from 'vue'
import { useWSStore } from '@/stores/websocket'
import { useAuthStore } from '@/stores/auth'

const WS_URL = import.meta.env.VITE_WS_URL || `ws://${location.host}/ws`
const RECONNECT_DELAYS = [1000, 2000, 4000, 8000, 15000, 30000] // 指数退避，最大 30s
const PING_INTERVAL = 10_000  // 10s 心跳

let socket: WebSocket | null = null
let pingTimer: number | null = null
let reconnectTimer: number | null = null

export function useWebSocket() {
  const wsStore = useWSStore()
  const authStore = useAuthStore()

  function connect() {
    if (socket?.readyState === WebSocket.OPEN) return

    // 构建 URL（如果有 API Key，通过 query 传递）
    let url = WS_URL
    if (authStore.apiKey) {
      url += `?api_key=${encodeURIComponent(authStore.apiKey)}`
    }

    socket = new WebSocket(url)

    socket.onopen = () => {
      wsStore.setConnected(true)
      startPing()
    }

    socket.onmessage = (event) => {
      wsStore.handleMessage(event.data)
    }

    socket.onclose = (event) => {
      wsStore.setConnected(false)
      stopPing()
      if (!event.wasClean) {
        scheduleReconnect()
      }
    }

    socket.onerror = () => {
      // onerror 后总是跟着 onclose，不需要单独处理
    }
  }

  function disconnect() {
    if (reconnectTimer) {
      clearTimeout(reconnectTimer)
      reconnectTimer = null
    }
    stopPing()
    if (socket) {
      socket.close(1000, 'client disconnect')
      socket = null
    }
    wsStore.setConnected(false)
  }

  function scheduleReconnect() {
    wsStore.incrementReconnect()
    const delay = RECONNECT_DELAYS[
      Math.min(wsStore.reconnectAttempts - 1, RECONNECT_DELAYS.length - 1)
    ]
    reconnectTimer = window.setTimeout(() => {
      connect()
    }, delay)
  }

  function startPing() {
    stopPing()
    pingTimer = window.setInterval(() => {
      if (socket?.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({ type: 'ping' }))
      }
    }, PING_INTERVAL)
  }

  function stopPing() {
    if (pingTimer) {
      clearInterval(pingTimer)
      pingTimer = null
    }
  }

  // 自动连接/断开
  onMounted(() => connect())
  onUnmounted(() => disconnect())

  return {
    connected: wsStore.connected,
    reconnectAttempts: wsStore.reconnectAttempts,
    connect,
    disconnect,
  }
}
```

### 7.2 usePolling — HTTP 降级轮询

```typescript
// composables/usePolling.ts

import { ref, onUnmounted, watch } from 'vue'
import { useWSStore } from '@/stores/websocket'

interface PollingConfig {
  fn: () => Promise<void>
  interval: number           // 毫秒
  immediate?: boolean        // 是否立即执行一次
}

/**
 * HTTP 轮询。仅在 WebSocket 断线时激活。
 *
 * 用法:
 *   const { start, stop } = usePolling({
 *     fn: () => nodeApi.listNodes(),
 *     interval: 3000,
 *   })
 *
 * 降级逻辑:
 *   WS 连接 → 停止轮询
 *   WS 断线 → 自动启动轮询
 */
export function usePolling(config: PollingConfig) {
  const wsStore = useWSStore()
  const active = ref(false)
  let timer: number | null = null

  function start() {
    if (active.value) return
    active.value = true
    if (config.immediate) {
      config.fn().catch(console.error)
    }
    timer = window.setInterval(() => {
      config.fn().catch(console.error)
    }, config.interval)
  }

  function stop() {
    active.value = false
    if (timer) {
      clearInterval(timer)
      timer = null
    }
  }

  // 自动根据 WS 状态启停
  const stopWatch = watch(
    () => wsStore.connected,
    (connected) => {
      if (connected) {
        stop()
      } else {
        start()
      }
    },
    { immediate: true },
  )

  onUnmounted(() => {
    stop()
    stopWatch()
  })

  return { active, start, stop }
}
```

### 7.3 useNodeContext — 节点上下文

```typescript
// composables/useNodeContext.ts

import { computed, watch } from 'vue'
import { useNodeStore } from '@/stores/node'
import type { TradingMode } from '@/types'

/**
 * 提供当前节点上下文。所有业务视图使用此 composable 获取 exchange + mode。
 *
 * 用法:
 *   const { exchange, mode, nodeId, isHalted } = useNodeContext()
 *   // 所有 API 调用使用 exchange.value 和 mode.value
 *
 * 当用户切换节点时，自动触发依赖数据重新加载。
 */
export function useNodeContext() {
  const nodeStore = useNodeStore()

  const exchange = computed(() => nodeStore.currentExchange)
  const mode = computed<TradingMode>(() => nodeStore.currentMode)
  const nodeId = computed(() => nodeStore.selectedNodeId)
  const currentNode = computed(() => nodeStore.currentNode)
  const isHalted = computed(() => nodeStore.isHalted)

  /**
   * 在节点切换时执行回调。用于重新加载视图数据。
   */
  function onNodeChange(callback: (nodeId: string) => void) {
    watch(nodeId, (newId) => {
      callback(newId)
    })
  }

  return { exchange, mode, nodeId, currentNode, isHalted, onNodeChange }
}
```

### 7.4 useFormat — 格式化工具

```typescript
// composables/useFormat.ts

import dayjs from 'dayjs'
import relativeTime from 'dayjs/plugin/relativeTime'
import 'dayjs/locale/zh-cn'

dayjs.extend(relativeTime)
dayjs.locale('zh-cn')

/**
 * 格式化工具集。
 *
 * 用法:
 *   const { fmtPrice, fmtPct, fmtTime, fmtAgo } = useFormat()
 */
export function useFormat() {

  /** 格式化价格: "42500.00" → "42,500.00" */
  function fmtPrice(value: string | number | null, decimals = 2): string {
    if (value === null || value === undefined) return '-'
    const num = typeof value === 'string' ? parseFloat(value) : value
    if (isNaN(num)) return '-'
    return num.toLocaleString('en-US', {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    })
  }

  /** 格式化百分比: 0.35 → "0.35%", -5.2 → "-5.20%" */
  function fmtPct(value: number | string | null, decimals = 2): string {
    if (value === null || value === undefined) return '-'
    const num = typeof value === 'string' ? parseFloat(value.replace('%', '')) : value
    if (isNaN(num)) return '-'
    return `${num >= 0 ? '+' : ''}${num.toFixed(decimals)}%`
  }

  /** 格式化时间戳: 1740481920000 → "2025-02-25 12:32:00" */
  function fmtTime(ms: number | null): string {
    if (!ms) return '-'
    return dayjs(ms).format('YYYY-MM-DD HH:mm:ss')
  }

  /** 格式化相对时间: 1740481920000 → "2分钟前" */
  function fmtAgo(ms: number | null): string {
    if (!ms) return '-'
    return dayjs(ms).fromNow()
  }

  /** 格式化持续时间: 86400 → "1d 0h 0m" */
  function fmtDuration(seconds: number | null): string {
    if (seconds === null || seconds === undefined) return '-'
    const d = Math.floor(seconds / 86400)
    const h = Math.floor((seconds % 86400) / 3600)
    const m = Math.floor((seconds % 3600) / 60)
    if (d > 0) return `${d}d ${h}h ${m}m`
    if (h > 0) return `${h}h ${m}m`
    return `${m}m ${Math.floor(seconds % 60)}s`
  }

  /** PnL 颜色: 正数绿色，负数红色，零灰色 */
  function pnlColor(value: string | number | null): string {
    if (value === null || value === undefined) return 'text-gray-400'
    const num = typeof value === 'string' ? parseFloat(value) : value
    if (num > 0) return 'text-green-500'
    if (num < 0) return 'text-red-500'
    return 'text-gray-400'
  }

  return { fmtPrice, fmtPct, fmtTime, fmtAgo, fmtDuration, pnlColor }
}
```

---

## 8. API Client 设计

### 8.1 统一 axios 实例

```typescript
// api/client.ts

import axios, { type AxiosInstance, type AxiosResponse, type InternalAxiosRequestConfig } from 'axios'
import type { ApiResponse, PaginatedData } from '@/types'
import { useAuthStore } from '@/stores/auth'

const BASE_URL = import.meta.env.VITE_API_BASE_URL || '/api/v1'

const client: AxiosInstance = axios.create({
  baseURL: BASE_URL,
  timeout: 10_000,
  headers: { 'Content-Type': 'application/json' },
})

// ── 请求拦截器: 注入 API Key ──────────────────────────────
client.interceptors.request.use((config: InternalAxiosRequestConfig) => {
  const authStore = useAuthStore()
  if (authStore.apiKey) {
    config.headers['X-Api-Key'] = authStore.apiKey
  }
  return config
})

// ── 响应拦截器: 解包 {code, message, data} ─────────────────
client.interceptors.response.use(
  (response: AxiosResponse<ApiResponse>) => {
    const body = response.data
    if (body.code !== 0) {
      // 业务错误 (code != 0 但 HTTP 200)
      const error = new Error(body.message || 'Unknown error')
      ;(error as any).code = body.code
      throw error
    }
    // 返回 data 部分，调用方不需要关心外层包装
    response.data = body.data as any
    return response
  },
  (error) => {
    // HTTP 错误 (4xx, 5xx)
    if (error.response?.data?.message) {
      error.message = error.response.data.message
    }
    // 401 → 清除 API Key，提示重新登录
    if (error.response?.status === 401) {
      const authStore = useAuthStore()
      authStore.clearApiKey()
    }
    return Promise.reject(error)
  },
)

// ── 辅助函数 ──────────────────────────────────────────────

/** GET 请求，返回解包后的 data */
export async function get<T>(url: string, params?: Record<string, unknown>): Promise<T> {
  const res = await client.get<T>(url, { params })
  return res.data
}

/** GET 分页请求，返回 PaginatedData */
export async function getPage<T>(url: string, params?: Record<string, unknown>): Promise<PaginatedData<T>> {
  const res = await client.get<PaginatedData<T>>(url, { params })
  return res.data
}

/** POST 请求 */
export async function post<T>(url: string, data?: unknown): Promise<T> {
  const res = await client.post<T>(url, data)
  return res.data
}

/** PUT 请求 */
export async function put<T>(url: string, data?: unknown): Promise<T> {
  const res = await client.put<T>(url, data)
  return res.data
}

/** DELETE 请求 */
export async function del<T>(url: string, params?: Record<string, unknown>): Promise<T> {
  const res = await client.delete<T>(url, { params })
  return res.data
}

export default client
```

### 8.2 API 模块文件

每个 API 模块文件封装对应后端路由，隐藏 URL 拼接细节。

```typescript
// api/nodes.ts
import { get, post } from './client'
import type { NodeStatus, DataFreshness, SystemResources } from '@/types'

export function listNodes(): Promise<NodeStatus[]> {
  return get<NodeStatus[]>('/nodes')
}

export function getNode(exchange: string, mode = 'live'): Promise<NodeStatus> {
  return get<NodeStatus>(`/nodes/${exchange}`, { mode })
}

export function sendCommand(exchange: string, type: string, payload = {}, reason: string, mode = 'live') {
  return post(`/nodes/${exchange}/command`, { type, payload, reason }, { params: { mode } })
}

export function getFreshness(exchange: string, mode = 'live'): Promise<{ node_id: string; symbols: DataFreshness[] }> {
  return get(`/nodes/${exchange}/freshness`, { mode })
}

export function getSystemResources(): Promise<SystemResources> {
  return get('/system/resources')
}
```

```typescript
// api/positions.ts
import { get, getPage, post } from './client'
import type { PositionSnapshot, PositionDetail, PositionHistory, PaginatedData } from '@/types'

export function listPositions(exchange: string, mode = 'live'): Promise<PositionSnapshot[]> {
  return get(`/positions/${exchange}`, { mode })
}

export function getPositionDetail(exchange: string, symbol: string, strategyId?: string, mode = 'live'): Promise<PositionDetail> {
  return get(`/positions/${exchange}/detail/${symbol}`, { strategy_id: strategyId, mode })
}

export function closePosition(exchange: string, symbol: string, reason: string, strategyId?: string, mode = 'live') {
  return post(`/positions/${exchange}/${symbol}/close`, { strategy_id: strategyId, reason }, { params: { mode } })
}

export function getPositionHistory(exchange: string, params?: { mode?: string; symbol?: string; limit?: number; offset?: number }): Promise<PaginatedData<PositionHistory>> {
  return getPage(`/positions/${exchange}/history`, params)
}
```

```typescript
// api/risk.ts
import { get, post } from './client'
import type { RiskStatus, RiskHistoryEntry, PaginatedData } from '@/types'

export function getRiskStatus(exchange: string, mode = 'live'): Promise<RiskStatus> {
  return get(`/risk/${exchange}`, { mode })
}

export function getRiskHistory(exchange: string, params?: { mode?: string; rule_id?: string; start_ms?: number; end_ms?: number; limit?: number }): Promise<PaginatedData<RiskHistoryEntry>> {
  return get(`/risk/${exchange}/history`, params)
}

export function emergencyStop(exchange: string, reason: string, mode = 'live') {
  return post(`/risk/${exchange}/emergency`, { reason }, { params: { mode } })
}

export function resumeFromHalt(exchange: string, reason: string, confirm: string, mode = 'live') {
  return post(`/risk/${exchange}/resume`, { reason, confirm }, { params: { mode } })
}
```

```typescript
// api/alerts.ts
import { getPage, post } from './client'
import type { Alert, PaginatedData } from '@/types'

export function listAlerts(params?: Record<string, unknown>): Promise<PaginatedData<Alert>> {
  return getPage('/alerts', params)
}

export function ackAlert(alertId: string) {
  return post(`/alerts/${alertId}/ack`)
}

export function dismissAlert(alertId: string) {
  return post(`/alerts/${alertId}/dismiss`)
}
```

```typescript
// api/decisions.ts
import { get, getPage } from './client'
import type { SignalSummary, DecisionTimeline, StrategyDecisionStats, PaginatedData } from '@/types'

export function listTraces(params?: Record<string, unknown>): Promise<PaginatedData<SignalSummary>> {
  return getPage('/decisions/traces', params)
}

export function getTrace(signalId: string) {
  return get(`/decisions/traces/${signalId}`)
}

export function getFullTrace(signalId: string) {
  return get(`/decisions/traces/${signalId}/full`)
}

export function getRiskCheck(traceId: string) {
  return get(`/decisions/risk-checks/${traceId}`)
}

export function getInterceptions(params?: Record<string, unknown>) {
  return getPage('/decisions/interceptions', params)
}

export function getRiskStats(params?: Record<string, unknown>) {
  return get('/decisions/risk/stats', params)
}

export function getTimeline(params?: Record<string, unknown>): Promise<DecisionTimeline> {
  return get('/decisions/stats/timeline', params)
}

export function getByStrategy(params?: Record<string, unknown>): Promise<StrategyDecisionStats[]> {
  return get('/decisions/stats/by-strategy', params)
}
```

```typescript
// api/strategy.ts
import { get, getPage } from './client'
import type { StrategyInfo, PaginatedData, SignalSummary } from '@/types'

export function listStrategies(exchange: string, mode = 'live'): Promise<StrategyInfo[]> {
  return get(`/strategy/${exchange}`, { mode })
}

export function getStrategy(exchange: string, strategyId: string, mode = 'live') {
  return get(`/strategy/${exchange}/${strategyId}`, { mode })
}

export function getStrategySignals(exchange: string, strategyId: string, params?: Record<string, unknown>): Promise<PaginatedData<SignalSummary>> {
  return getPage(`/strategy/${exchange}/${strategyId}/signals`, params)
}

export function getStrategyAudit(exchange: string, strategyId: string, limit = 20) {
  return get(`/strategy/${exchange}/${strategyId}/audit`, { limit })
}
```

```typescript
// api/market.ts
import { get } from './client'
import type { CandleData } from '@/types'

export function getCandles(exchange: string, symbol: string, interval = '1m', mode = 'live'): Promise<CandleData[]> {
  return get(`/market/${exchange}/candles`, { symbol, interval, mode })
}

export function getSymbols(exchange: string, mode = 'live'): Promise<string[]> {
  return get(`/market/${exchange}/symbols`, { mode })
}

export function getMarketStatus(exchange: string, mode = 'live') {
  return get(`/market/${exchange}/status`, { mode })
}
```

```typescript
// api/ai.ts
import { get, post } from './client'
import type { AIAction, PatrolReport } from '@/types'

export function getAIStatus(exchange: string, mode = 'live') {
  return get(`/ai/${exchange}/status`, { mode })
}

export function getPending(exchange: string, mode = 'live'): Promise<AIAction[]> {
  return get(`/ai/${exchange}/pending`, { mode })
}

export function approveAction(exchange: string, actionId: string, mode = 'live') {
  return post(`/ai/${exchange}/action/${actionId}/approve`, undefined, { params: { mode } })
}

export function rejectAction(exchange: string, actionId: string, reason: string, mode = 'live') {
  return post(`/ai/${exchange}/action/${actionId}/reject`, { reason }, { params: { mode } })
}

export function chat(exchange: string, message: string, sessionId?: string | null, mode = 'live') {
  return post(`/ai/${exchange}/chat`, { message, session_id: sessionId }, { params: { mode } })
}

export function getChatHistory(exchange: string, mode = 'live', limit = 50) {
  return get(`/ai/${exchange}/chat/history`, { mode, limit })
}

export function getLatestPatrol(exchange: string, mode = 'live'): Promise<PatrolReport> {
  return get(`/ai/${exchange}/patrol/latest`, { mode })
}
```

```typescript
// api/config.ts
import { get, put, del } from './client'
import type { RiskConfig } from '@/types'

export function getConfig(exchange: string, mode = 'live'): Promise<{ exchange: string; mode: string; params: RiskConfig }> {
  return get(`/config/${exchange}`, { mode })
}

export function updateConfig(exchange: string, params: Partial<RiskConfig>, reason: string, mode = 'live') {
  return put(`/config/${exchange}`, { params, reason }, { params: { mode } })
}

export function updateConfigKey(exchange: string, key: string, value: number, reason: string, mode = 'live') {
  return put(`/config/${exchange}/${key}`, null, { params: { value, reason, mode } })
}

export function resetConfig(exchange: string, mode = 'live') {
  return del(`/config/${exchange}/reset`, { mode })
}
```

```typescript
// api/audit.ts
import { getPage } from './client'
import type { AuditEntry, PaginatedData } from '@/types'

export function listAuditLogs(params?: Record<string, unknown>): Promise<PaginatedData<AuditEntry>> {
  return getPage('/audit', params)
}
```

---

## 9. 核心视图数据流设计

### 9.1 OpsMonitor — 运维监控中枢 (P0)

```
数据流:
  WS snapshot.nodes ──→ nodeStore.nodes ──→ 节点卡片列表
  WS snapshot.portfolio ──→ wsStore.portfolio ──→ 顶部汇总
  WS event:alert ──→ alertStore.wsAlerts ──→ AlertBanner
  HTTP GET /nodes/{exchange}/freshness ──→ 新鲜度表格 (5s 轮询)
  HTTP GET /system/resources ──→ 系统资源卡片 (10s 轮询)

布局:
  ┌──────────────────────────────────────────────────┐
  │  [AlertBanner — 告警横幅]                         │
  │  [SuggestionBar — AI 建议 (如有)]                 │
  ├──────────────────────────────────────────────────┤
  │  [Portfolio 汇总]  equity | pnl | margin | pos   │
  ├──────────────────────────────────────────────────┤
  │  [节点卡片网格]                                   │
  │  ┌────────────┐ ┌────────────┐ ┌────────────┐   │
  │  │binance_live│ │binance_paper│ │ okx_live   │   │
  │  │ RUNNING    │ │ RUNNING    │ │ STOPPED    │   │
  │  │ 3 positions│ │ 0 positions│ │ -          │   │
  │  │ READY      │ │ READY      │ │ -          │   │
  │  └────────────┘ └────────────┘ └────────────┘   │
  ├──────────────────────────────────────────────────┤
  │  [数据新鲜度表格]                                  │
  │  BTCUSDT 1m  | 2.3s ago  | fresh (green)        │
  │  ETHUSDT 1m  | 45s ago   | stale (yellow)       │
  ├──────────────────────────────────────────────────┤
  │  [最近告警列表]                                    │
  │  risk_trigger | critical | R1 triggered | [ACK]  │
  ├──────────────────────────────────────────────────┤
  │  [系统资源]  CPU 12% | RAM 45% | Disk 32%        │
  └──────────────────────────────────────────────────┘

交互:
  - 点击节点卡片 → 选中该节点，全局 nodeStore 更新
  - 点击 [ACK] → POST /alerts/{id}/ack
  - 点击紧急停止按钮 → ConfirmDialog → POST /risk/{exchange}/emergency
```

### 9.2 RiskBrain — 风险合规大脑 (P0)

```
数据流:
  HTTP GET /risk/{exchange}?mode= ──→ riskStore ──→ R1-R8 仪表盘
  HTTP GET /risk/{exchange}/history ──→ 触发历史表格
  HTTP GET /config/{exchange}?mode= ──→ 配置面板

布局:
  ┌──────────────────────────────────────────────────┐
  │  [EmergencyBar — HALTED 状态横幅 (如 halted)]     │
  ├──────────────────────────────────────────────────┤
  │  [引擎状态]  READY / HALTED                       │
  │  [自动恢复阈值]  3.5% (R1 阈值 * 70%)             │
  ├──────────────────────────────────────────────────┤
  │  [R1-R8 仪表盘网格]                               │
  │  ┌─────────┐ ┌─────────┐ ┌─────────┐            │
  │  │ R1 65%  │ │ R2 42%  │ │ R3 28%  │            │
  │  │ [=====] │ │ [====]  │ │ [===]   │            │
  │  │ yellow  │ │ green   │ │ green   │            │
  │  └─────────┘ └─────────┘ └─────────┘            │
  │  ┌─────────┐ ┌─────────┐ ┌─────────┐            │
  │  │ R4 0%   │ │ R5 72%  │ │ R6 35%  │            │
  │  │ green   │ │ orange  │ │ green   │            │
  │  └─────────┘ └─────────┘ └─────────┘            │
  │  ┌─────────┐ ┌─────────┐                         │
  │  │ R7 PASS │ │ R8 N/A  │                         │
  │  │ green   │ │ gray    │                         │
  │  └─────────┘ └─────────┘                         │
  ├──────────────────────────────────────────────────┤
  │  [风控触发历史] (DataTable, 分页)                   │
  ├──────────────────────────────────────────────────┤
  │  [配置面板]  R1: 5% → [编辑] | R2: 2% → [编辑]   │
  │  [恢复按钮] (仅 HALTED 时显示, 需 ConfirmDialog)   │
  └──────────────────────────────────────────────────┘

交互:
  - 点击 ProgressGauge → 展开规则详情
  - 编辑配置 → ConfirmDialog(输入 reason) → PUT /config/{exchange}
  - 恢复按钮 → ConfirmDialog(输入 "CONFIRM") → POST /risk/{exchange}/resume
  - 紧急停止 → ConfirmDialog → POST /risk/{exchange}/emergency
```

### 9.3 PositionLife — 仓位生命周期管理 (P1)

```
数据流:
  WS snapshot.positions ──→ positionStore ──→ 持仓表格
  HTTP GET /positions/{exchange}/detail/{symbol} ──→ 持仓详情面板
  HTTP GET /positions/{exchange}/history ──→ 历史表格

布局:
  ┌──────────────────────────────────────────────────┐
  │  [当前持仓表格]                                    │
  │  Symbol | Side | Qty | Entry | Current | PnL     │
  │  BTCUSDT  LONG  0.5   42500   42800    +150      │
  │    └─ TP: 45000 (ACTIVE, 5.15%) SL: 40000 (6.54%)│
  │  ETHUSDT  SHORT 2.0   2200    2180     +40       │
  │    └─ TP: 2000  (ACTIVE, 9.1%)  SL: 2300  (5.5%) │
  ├──────────────────────────────────────────────────┤
  │  [持仓详情面板] (点击行展开)                        │
  │  ├─ 决策链路: Signal → RiskCheck → OrderIntent    │
  │  ├─ TP/SL 距离可视化 (进度条)                      │
  │  └─ [手动平仓] 按钮                                │
  ├──────────────────────────────────────────────────┤
  │  [历史持仓表格] (DataTable, 分页)                   │
  └──────────────────────────────────────────────────┘

交互:
  - 点击行 → 展开详情 → GET /positions/{exchange}/detail/{symbol}
  - 手动平仓 → ConfirmDialog(输入 reason) → POST /positions/{exchange}/{symbol}/close
  - TP/SL 进度条: green(>10%), yellow(5-10%), red(<5%)
```

### 9.4 DecisionLab — 决策信号实验室 (P1)

```
数据流:
  HTTP GET /decisions/traces?node_id= ──→ decisionStore.traces ──→ 信号流水
  HTTP GET /decisions/traces/{id}/full ──→ 完整决策链路
  HTTP GET /decisions/stats/timeline ──→ 时间线图表
  HTTP GET /decisions/stats/by-strategy ──→ 策略对比表

布局:
  ┌──────────────────────────────────────────────────┐
  │  [统计卡片]  总信号 150 | 通过 120 | 拒绝 20      │
  │              通过率 80% | 削减 10                  │
  ├──────────────────────────────────────────────────┤
  │  [决策时间线图表] (ECharts 柱状图)                  │
  │  │ ██ approved  ░░ denied  ▒▒ reduced             │
  │  │ ██████░░▒▒   █████░     ████████░░▒            │
  │  └─────────────────────────────────────           │
  ├──────────────────────────────────────────────────┤
  │  [信号流水表格] (DataTable, 分页, 可筛选)           │
  │  Time | Symbol | Strategy | Direction | Decision  │
  ├──────────────────────────────────────────────────┤
  │  [决策链路面板] (点击行展开, TimelineView)          │
  │  Signal ──→ R0 ──→ R1..R8 ──→ Order ──→ Fill     │
  └──────────────────────────────────────────────────┘

交互:
  - 筛选: 品种、策略、时间范围、决策结果
  - 点击行 → GET /decisions/traces/{id}/full → TimelineView 展开
  - 时间粒度切换: 1h / 4h / 1d
```

### 9.5 StrategyLab — 策略实验室 (P2)

```
数据流:
  HTTP GET /strategy/{exchange}?mode= ──→ 策略卡片列表
  HTTP GET /strategy/{exchange}/{id} ──→ 策略详情
  HTTP GET /strategy/{exchange}/{id}/signals ──→ 历史信号

布局:
  ┌──────────────────────────────────────────────────┐
  │  [策略卡片网格]                                    │
  │  ┌────────────────┐  ┌────────────────┐          │
  │  │ MACrossStrategy │  │ RSIStrategy    │          │
  │  │ BTCUSDT         │  │ ETHUSDT        │          │
  │  │ Signals: 150    │  │ Signals: 80    │          │
  │  │ Win: 65%        │  │ Win: 58%       │          │
  │  │ Enabled: Yes    │  │ Enabled: Yes   │          │
  │  └────────────────┘  └────────────────┘          │
  ├──────────────────────────────────────────────────┤
  │  [策略详情面板] (点击卡片展开)                      │
  │  ├─ 参数快照 (v1 只读): fast=7, slow=25           │
  │  ├─ 绩效统计: win_rate, avg_pnl                   │
  │  └─ 历史信号表格                                   │
  └──────────────────────────────────────────────────┘

注意: v1 策略参数只读，不支持动态修改（v2 功能）
```

### 9.6 MarketView — 实时行情 (P2)

```
数据流:
  HTTP GET /market/{exchange}/candles?symbol=&interval= ──→ K 线图表
  HTTP GET /market/{exchange}/symbols ──→ 品种列表
  HTTP GET /market/{exchange}/status ──→ 连接状态

布局:
  ┌──────────────────────────────────────────────────┐
  │  [品种选择器] BTCUSDT | ETHUSDT | ...             │
  │  [K线周期]    1m | 5m | 15m | 1h | 4h | 1d       │
  ├──────────────────────────────────────────────────┤
  │  [K 线图表] (ECharts candlestick)                  │
  │  ┌──────────────────────────────────────────┐    │
  │  │                                          │    │
  │  │     ╔══╗                                 │    │
  │  │     ║  ║  ╔══╗                           │    │
  │  │  ╔══╝  ╚══╝  ║   ╔══╗                   │    │
  │  │  ║            ╚═══╝  ║                   │    │
  │  │  ╚═══════════════════╝                   │    │
  │  │                                          │    │
  │  └──────────────────────────────────────────┘    │
  ├──────────────────────────────────────────────────┤
  │  [连接状态]  market_ws: connected | redis: ok     │
  │  [数据新鲜度] BTCUSDT: 2.3s ago (fresh)           │
  └──────────────────────────────────────────────────┘

刷新策略: 切换品种/周期时调用 HTTP API，不依赖 WS
```

### 9.7 AITrader — AI 交易员 (P1)

```
数据流:
  WS event:ai_suggestion ──→ aiStore.pendingActions ──→ 建议卡片
  HTTP GET /ai/{exchange}/pending ──→ 待处理列表
  HTTP POST /ai/{exchange}/chat ──→ 聊天消息
  HTTP GET /ai/{exchange}/patrol/latest ──→ 巡检报告

布局:
  ┌──────────────────────────────────────────────────┐
  │  [Tab 切换]  建议 | 聊天 | 巡检 | 历史             │
  ├──────────────────────────────────────────────────┤
  │  [建议 Tab]                                       │
  │  ┌────────────────────────────────────────────┐  │
  │  │ Tier 2: PAUSE_STRATEGY                     │  │
  │  │ Reason: High rejection rate for MACross    │  │
  │  │ Expires: 4m 32s                            │  │
  │  │ [Approve] [Reject]                         │  │
  │  └────────────────────────────────────────────┘  │
  │                                                   │
  │  [聊天 Tab]                                       │
  │  ┌────────────────────────────────────────────┐  │
  │  │ User: How are positions performing?        │  │
  │  │ AI:   Current BTCUSDT LONG +0.35%. R1     │  │
  │  │       usage at 65%, within normal range.   │  │
  │  │                                            │  │
  │  │ [输入框]                        [Send]      │  │
  │  └────────────────────────────────────────────┘  │
  │                                                   │
  │  [巡检 Tab]                                       │
  │  Last patrol: 2 min ago                           │
  │  Risk assessment: NORMAL                          │
  │  Anomalies: 0 | Suggestions: 0                   │
  └──────────────────────────────────────────────────┘

交互:
  - Approve → ConfirmDialog (Tier3 需二次确认) → POST /ai/{exchange}/action/{id}/approve
  - Reject → 输入 reason → POST /ai/{exchange}/action/{id}/reject
  - Chat → POST /ai/{exchange}/chat → 追加到 chatMessages
```

---

## 10. 关键公共组件

### 10.1 NodeSelector

```vue
<!-- components/NodeSelector.vue -->
<script setup lang="ts">
import { useNodeStore } from '@/stores/node'

const nodeStore = useNodeStore()
</script>

<template>
  <select
    :value="nodeStore.selectedNodeId"
    @change="nodeStore.selectNode(($event.target as HTMLSelectElement).value)"
    class="..."
  >
    <option
      v-for="opt in nodeStore.nodeOptions"
      :key="opt.value"
      :value="opt.value"
    >
      {{ opt.label }}
      <span v-if="opt.risk_state === 'HALTED'"> [HALTED]</span>
    </option>
  </select>
</template>
```

### 10.2 AlertBanner

```vue
<!-- components/AlertBanner.vue -->
<script setup lang="ts">
import { useAlertStore } from '@/stores/alert'
import { useFormat } from '@/composables/useFormat'

const alertStore = useAlertStore()
const { fmtAgo } = useFormat()

function severityClass(severity: string) {
  return {
    warning: 'bg-yellow-50 border-yellow-400 text-yellow-800',
    error: 'bg-orange-50 border-orange-400 text-orange-800',
    critical: 'bg-red-50 border-red-400 text-red-800',
  }[severity] || 'bg-gray-50'
}
</script>

<template>
  <div
    v-if="alertStore.topAlert"
    :class="['border-l-4 p-3 flex items-center justify-between', severityClass(alertStore.topAlert.severity)]"
  >
    <div class="flex items-center gap-2">
      <span class="font-semibold uppercase text-xs">{{ alertStore.topAlert.severity }}</span>
      <span>{{ alertStore.topAlert.message }}</span>
      <span class="text-xs opacity-60">{{ fmtAgo(alertStore.topAlert.timestamp_ms) }}</span>
    </div>
    <div class="flex gap-2">
      <button @click="alertStore.ackAlert(alertStore.topAlert!.alert_id)" class="text-xs underline">
        ACK
      </button>
      <button @click="alertStore.dismissAlert(alertStore.topAlert!.alert_id)" class="text-xs underline">
        Dismiss
      </button>
      <span class="text-xs" v-if="alertStore.unreadCount > 1">
        +{{ alertStore.unreadCount - 1 }} more
      </span>
    </div>
  </div>
</template>
```

### 10.3 ConfirmDialog

```vue
<!-- components/ConfirmDialog.vue -->
<script setup lang="ts">
import { ref } from 'vue'

const props = defineProps<{
  title: string
  message: string
  confirmText?: string        // 需要输入的确认文字（如 "CONFIRM"）
  requireReason?: boolean     // 是否需要输入原因
  dangerLevel?: 'normal' | 'warning' | 'danger'
}>()

const emit = defineEmits<{
  confirm: [reason: string]
  cancel: []
}>()

const reason = ref('')
const confirmInput = ref('')
const isValid = computed(() => {
  if (props.confirmText && confirmInput.value !== props.confirmText) return false
  if (props.requireReason && !reason.value.trim()) return false
  return true
})

function handleConfirm() {
  if (!isValid.value) return
  emit('confirm', reason.value)
}
</script>

<template>
  <div class="fixed inset-0 bg-black/50 flex items-center justify-center z-50">
    <div class="bg-white rounded-lg shadow-xl max-w-md w-full p-6">
      <h3 class="text-lg font-semibold" :class="{ 'text-red-600': dangerLevel === 'danger' }">
        {{ title }}
      </h3>
      <p class="mt-2 text-gray-600">{{ message }}</p>

      <div v-if="requireReason" class="mt-4">
        <label class="block text-sm font-medium text-gray-700">Reason (required)</label>
        <input v-model="reason" type="text" class="mt-1 w-full border rounded px-3 py-2" />
      </div>

      <div v-if="confirmText" class="mt-4">
        <label class="block text-sm font-medium text-gray-700">
          Type "{{ confirmText }}" to confirm
        </label>
        <input v-model="confirmInput" type="text" class="mt-1 w-full border rounded px-3 py-2" />
      </div>

      <div class="mt-6 flex justify-end gap-3">
        <button @click="emit('cancel')" class="px-4 py-2 border rounded">Cancel</button>
        <button
          @click="handleConfirm"
          :disabled="!isValid"
          :class="[
            'px-4 py-2 rounded text-white',
            dangerLevel === 'danger' ? 'bg-red-600 disabled:bg-red-300' : 'bg-blue-600 disabled:bg-blue-300',
          ]"
        >
          Confirm
        </button>
      </div>
    </div>
  </div>
</template>
```

### 10.4 ProgressGauge

```vue
<!-- components/ProgressGauge.vue -->
<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{
  label: string
  value: number | null       // usage_pct (0-100+)
  threshold?: string
  current?: string
  status: string             // PASS | WARN | FAIL | N/A
}>()

const colorClass = computed(() => {
  if (props.value === null) return 'bg-gray-300'
  if (props.value >= 100) return 'bg-red-500'
  if (props.value >= 80) return 'bg-orange-500'
  if (props.value >= 60) return 'bg-yellow-500'
  return 'bg-green-500'
})

const widthPct = computed(() => {
  if (props.value === null) return 0
  return Math.min(props.value, 100)
})
</script>

<template>
  <div class="p-3 border rounded-lg">
    <div class="flex justify-between items-center mb-1">
      <span class="text-sm font-medium">{{ label }}</span>
      <span class="text-xs" :class="{ 'text-red-600 font-bold': status === 'FAIL' }">
        {{ value !== null ? `${value.toFixed(0)}%` : 'N/A' }}
      </span>
    </div>
    <div class="w-full bg-gray-200 rounded-full h-2">
      <div
        :class="['h-2 rounded-full transition-all', colorClass]"
        :style="{ width: `${widthPct}%` }"
      />
    </div>
    <div class="flex justify-between text-xs text-gray-400 mt-1">
      <span>{{ current || '-' }}</span>
      <span>{{ threshold || '-' }}</span>
    </div>
  </div>
</template>
```

### 10.5 ConnectionBanner

```vue
<!-- components/ConnectionBanner.vue -->
<script setup lang="ts">
import { computed } from 'vue'
import { useWSStore } from '@/stores/websocket'

const wsStore = useWSStore()

const showBanner = computed(() => !wsStore.connected)
const level = computed(() => {
  if (wsStore.snapshotAge > 30) return 'error'
  return 'warning'
})
const message = computed(() => {
  if (level.value === 'error') return 'Connection lost. Data may be outdated. Polling for updates...'
  return 'Connection interrupted. Reconnecting...'
})
</script>

<template>
  <div
    v-if="showBanner"
    :class="[
      'px-4 py-2 text-sm text-center',
      level === 'error' ? 'bg-red-100 text-red-700' : 'bg-yellow-100 text-yellow-700',
    ]"
  >
    {{ message }}
    <span class="ml-2 text-xs opacity-60">
      (attempt #{{ wsStore.reconnectAttempts }})
    </span>
  </div>
</template>
```

---

## 11. MainLayout 设计

```vue
<!-- layouts/MainLayout.vue -->
<script setup lang="ts">
import { useWebSocket } from '@/composables/useWebSocket'
import { usePolling } from '@/composables/usePolling'
import * as nodeApi from '@/api/nodes'
import * as alertApi from '@/api/alerts'
import { useNodeStore } from '@/stores/node'
import { useAlertStore } from '@/stores/alert'

// 建立 WebSocket 连接
useWebSocket()

// 降级轮询: WS 断线时自动启动
usePolling({
  fn: async () => {
    const nodes = await nodeApi.listNodes()
    useNodeStore().updateNodes(nodes)
  },
  interval: 3000,
})

usePolling({
  fn: async () => {
    await useAlertStore().fetchAlerts({ status: 'active', limit: 20 })
  },
  interval: 5000,
})
</script>

<template>
  <div class="flex h-screen bg-gray-50">
    <!-- 侧栏导航 -->
    <aside class="w-56 bg-gray-900 text-white flex flex-col">
      <div class="p-4 text-lg font-bold border-b border-gray-700">
        Z-Trade
      </div>
      <nav class="flex-1 py-4">
        <router-link
          v-for="route in sidebarRoutes"
          :key="route.path"
          :to="route.path"
          class="block px-4 py-2 hover:bg-gray-800 transition"
          active-class="bg-gray-700"
        >
          {{ route.meta.title }}
        </router-link>
      </nav>
    </aside>

    <!-- 主内容区 -->
    <div class="flex-1 flex flex-col overflow-hidden">
      <!-- 顶栏 -->
      <header class="h-14 bg-white border-b flex items-center px-4 justify-between">
        <NodeSelector />
        <div class="flex items-center gap-4">
          <!-- 告警计数 -->
          <span v-if="alertStore.unreadCount > 0" class="text-red-500 text-sm">
            {{ alertStore.unreadCount }} alerts
          </span>
          <!-- AI 建议计数 -->
          <span v-if="aiStore.hasPending" class="text-blue-500 text-sm">
            {{ aiStore.pendingCount }} suggestions
          </span>
        </div>
      </header>

      <!-- 连接状态横幅 -->
      <ConnectionBanner />

      <!-- 告警横幅 -->
      <AlertBanner />

      <!-- AI 建议横幅 -->
      <SuggestionBar />

      <!-- 页面内容 -->
      <main class="flex-1 overflow-auto p-4">
        <router-view />
      </main>
    </div>
  </div>
</template>
```

---

## 12. WebSocket 降级策略实现

### 12.1 两级降级状态机

```
                    ┌─────────────────┐
    WS connected ──→│  NORMAL (WS)    │
                    │  snapshot: WS    │
                    │  alerts: WS     │
                    └────────┬────────┘
                             │ WS disconnect
                             ▼
                    ┌─────────────────┐
    0-30 seconds ──→│  DEGRADED_L1    │
                    │  data: frozen   │
                    │  nodes: poll 3s │
                    │  alerts: poll 5s│
                    │  banner: yellow │
                    └────────┬────────┘
                             │ >30s still disconnected
                             ▼
                    ┌─────────────────┐
    >30 seconds ───→│  DEGRADED_L2    │
                    │  nodes: poll 5s │
                    │  alerts: poll 5s│
                    │  positions: 5s  │
                    │  banner: red    │
                    └────────┬────────┘
                             │ WS reconnect
                             ▼
                    ┌─────────────────┐
                    │  NORMAL (WS)    │←── 停止所有轮询
                    │  snapshot: WS   │    隐藏 banner
                    │  alerts: WS     │    等待首个 snapshot
                    └─────────────────┘
```

### 12.2 降级轮询配置

| 数据 | 正常模式 | L1 降级 (0-30s) | L2 降级 (>30s) |
|------|---------|----------------|----------------|
| 节点状态 | WS snapshot 2s | HTTP /nodes 3s | HTTP /nodes 5s |
| 持仓 | WS snapshot 2s | 冻结最后帧 | HTTP /positions 5s |
| Portfolio | WS snapshot 2s | 冻结最后帧 | 冻结最后帧 |
| 告警 | WS event 实时 | HTTP /alerts 5s | HTTP /alerts 5s |
| AI 建议 | WS event 实时 | HTTP /ai/pending 10s | HTTP /ai/pending 10s |

---

## 13. 构建与环境配置

### 13.1 vite.config.ts

```typescript
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import { resolve } from 'path'

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src'),
    },
  },
  server: {
    port: 3000,
    proxy: {
      '/api': {
        target: 'http://localhost:8080',
        changeOrigin: true,
      },
      '/ws': {
        target: 'ws://localhost:8080',
        ws: true,
      },
    },
  },
  build: {
    outDir: '../ztrade/webapi/static/admin',  // 构建产物直接输出到后端 static 目录
    emptyOutDir: true,
  },
})
```

### 13.2 环境变量

```env
# .env.development
VITE_API_BASE_URL=/api/v1
VITE_WS_URL=ws://localhost:8080/ws

# .env.production
VITE_API_BASE_URL=/api/v1
VITE_WS_URL=
# 空值 → 使用 ws://${location.host}/ws 自动推断
```

### 13.3 package.json 关键依赖

```json
{
  "dependencies": {
    "vue": "^3.4.0",
    "vue-router": "^4.3.0",
    "pinia": "^2.2.0",
    "axios": "^1.7.0",
    "dayjs": "^1.11.0",
    "echarts": "^5.5.0",
    "vue-echarts": "^7.0.0"
  },
  "devDependencies": {
    "typescript": "^5.4.0",
    "@vitejs/plugin-vue": "^5.0.0",
    "vite": "^5.4.0",
    "tailwindcss": "^3.4.0",
    "autoprefixer": "^10.4.0",
    "postcss": "^8.4.0"
  }
}
```

---

## 14. 新建文件清单

### 14.1 项目骨架 (8 个配置文件)

| 文件 | 说明 |
|------|------|
| `web/index.html` | HTML 入口 |
| `web/vite.config.ts` | Vite 配置 |
| `web/tsconfig.json` | TypeScript 配置 |
| `web/package.json` | 依赖管理 |
| `web/tailwind.config.ts` | TailwindCSS 配置 |
| `web/postcss.config.js` | PostCSS 配置 |
| `web/.env.development` | 开发环境变量 |
| `web/.env.production` | 生产环境变量 |

### 14.2 TypeScript 类型 (12 个)

| 文件 | 说明 |
|------|------|
| `src/types/index.ts` | 统一导出 |
| `src/types/api.ts` | ApiResponse, PaginatedData |
| `src/types/node.ts` | NodeStatus, DataFreshness |
| `src/types/position.ts` | PositionSnapshot, BracketInfo |
| `src/types/risk.ts` | RiskStatus, RuleStatus |
| `src/types/alert.ts` | Alert, AlertType |
| `src/types/decision.ts` | SignalSummary, DecisionTimeline |
| `src/types/strategy.ts` | StrategyInfo |
| `src/types/market.ts` | CandleData |
| `src/types/ai.ts` | AIAction, ChatMessage |
| `src/types/audit.ts` | AuditEntry |
| `src/types/ws.ts` | WSSnapshot, PortfolioSummary |

### 14.3 Stores (8 个)

| 文件 | 说明 |
|------|------|
| `src/stores/node.ts` | 节点管理 |
| `src/stores/websocket.ts` | WS 连接 + 快照分发 |
| `src/stores/position.ts` | 持仓 |
| `src/stores/risk.ts` | 风控 |
| `src/stores/alert.ts` | 告警 |
| `src/stores/decision.ts` | 决策流水 |
| `src/stores/ai.ts` | AI 交易员 |
| `src/stores/auth.ts` | 认证 |

### 14.4 Composables (4 个)

| 文件 | 说明 |
|------|------|
| `src/composables/useWebSocket.ts` | WS 连接管理 |
| `src/composables/usePolling.ts` | HTTP 降级轮询 |
| `src/composables/useNodeContext.ts` | 节点上下文 |
| `src/composables/useFormat.ts` | 格式化工具 |

### 14.5 API Client (11 个)

| 文件 | 端点数 |
|------|--------|
| `src/api/client.ts` | (基础设施) |
| `src/api/nodes.ts` | 5 |
| `src/api/positions.ts` | 4 |
| `src/api/risk.ts` | 4 |
| `src/api/alerts.ts` | 3 |
| `src/api/decisions.ts` | 8 |
| `src/api/strategy.ts` | 4 |
| `src/api/market.ts` | 3 |
| `src/api/ai.ts` | 7 |
| `src/api/config.ts` | 4 |
| `src/api/audit.ts` | 1 |

### 14.6 Views (9 个)

| 文件 | 优先级 |
|------|--------|
| `src/views/OpsMonitor.vue` | P0 |
| `src/views/RiskBrain.vue` | P0 |
| `src/views/PositionLife.vue` | P1 |
| `src/views/DecisionLab.vue` | P1 |
| `src/views/AITrader.vue` | P1 |
| `src/views/StrategyLab.vue` | P2 |
| `src/views/MarketView.vue` | P2 |
| `src/views/BacktestView.vue` | P2 |
| `src/views/AuditView.vue` | P2 |

### 14.7 Components (10 个)

| 文件 | 说明 |
|------|------|
| `src/components/NodeSelector.vue` | 节点选择下拉 |
| `src/components/AlertBanner.vue` | 告警横幅 |
| `src/components/SuggestionBar.vue` | AI 建议横幅 |
| `src/components/EmergencyBar.vue` | HALTED 状态横幅 |
| `src/components/StatusDot.vue` | 状态圆点 |
| `src/components/ProgressGauge.vue` | 进度仪表盘 |
| `src/components/ConfirmDialog.vue` | 二次确认弹窗 |
| `src/components/DataTable.vue` | 通用数据表格 |
| `src/components/TimelineView.vue` | 时间线组件 |
| `src/components/ConnectionBanner.vue` | WS 连接状态横幅 |

### 14.8 Layouts + Styles (3 个)

| 文件 | 说明 |
|------|------|
| `src/layouts/MainLayout.vue` | 主布局 |
| `src/styles/variables.css` | CSS 变量 |
| `src/styles/global.css` | 全局样式 |

**总计: 约 70 个文件**

---

## 15. 实施优先级

| Phase | 内容 | 文件数 | 预估工时 |
|-------|------|--------|---------|
| **Phase 1** | 骨架搭建: Vite + Router + Client + Types + Auth | 25 | 4h |
| **Phase 2** | WS + Stores + Composables + MainLayout | 15 | 4h |
| **Phase 3** | P0 视图: OpsMonitor + RiskBrain + 公共组件 | 10 | 4h |
| **Phase 4** | P1 视图: PositionLife + DecisionLab + AITrader | 6 | 4h |
| **Phase 5** | P2 视图: StrategyLab + MarketView + Backtest + Audit | 6 | 4h |

---

## 16. 验证清单

- [ ] `npm run dev` 启动成功，首页加载无报错
- [ ] WebSocket 连接建立，2s 收到首个 snapshot
- [ ] NodeSelector 切换节点，所有视图数据随之刷新
- [ ] WS 断线后 3s 内显示降级 banner 并启动 HTTP 轮询
- [ ] WS 重连后停止轮询，banner 消失
- [ ] AlertBanner 实时显示 WS 推送的告警
- [ ] ConfirmDialog 在危险操作（平仓/恢复/配置修改）前弹出
- [ ] ProgressGauge 颜色: green(<60%) / yellow(60-80%) / orange(80-100%) / red(>=100%)
- [ ] R8 显示 N/A (gray)，不显示进度条
- [ ] 手动平仓需要输入 reason
- [ ] 从 HALTED 恢复需要输入 "CONFIRM"
- [ ] API Key 通过 localStorage 持久化，每个请求自动注入 X-Api-Key
- [ ] 所有 API 调用的 mode 参数正确传递 (默认 "live")
- [ ] K 线图表 ECharts 正确渲染 OHLCV 数据
- [ ] 决策链路 TimelineView 正确展示 Signal → RiskCheck → OrderIntent 流程
- [ ] `npm run build` 产物输出到 `ztrade/webapi/static/admin/`
- [ ] 生产模式下 WS URL 自动推断为 `ws://${location.host}/ws`
