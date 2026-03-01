/* Z-Trade Admin UI — Vue 3 CDN SPA (Full M10 Implementation) */

const { createApp, ref, reactive, computed, watch, onMounted, onUnmounted, nextTick, defineComponent } = Vue;

// ═══════════════════════════════════════════════════════════════════════════════
// 1. API Client Layer
// ═══════════════════════════════════════════════════════════════════════════════

const API = '/api/v1';

async function api(method, path, body) {
  const apiKey = localStorage.getItem('ztrade_api_key') || '';
  const opts = {
    method,
    headers: {
      'Content-Type': 'application/json',
      'X-Api-Key': apiKey,
    },
  };
  if (body) opts.body = JSON.stringify(body);
  const res = await fetch(API + path, opts);
  if (res.status === 401) {
    localStorage.removeItem('ztrade_api_key');
    store.authenticated = false;
    throw new Error('Unauthorized');
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || err.message || res.statusText);
  }
  const json = await res.json();
  // Handle unified {code, message, data} envelope
  if (json.code !== undefined) {
    if (json.code !== 0) throw new Error(json.message || 'API Error');
    return json.data !== undefined ? json.data : json;
  }
  return json;
}

const get = (path) => api('GET', path);
const post = (path, body) => api('POST', path, body);
const put = (path, body) => api('PUT', path, body);
const del = (path) => api('DELETE', path);

// ═══════════════════════════════════════════════════════════════════════════════
// 2. Format Helpers
// ═══════════════════════════════════════════════════════════════════════════════

function fmtPct(v, decimals = 2) {
  if (v == null || v === '') return '-';
  const n = typeof v === 'string' ? parseFloat(v.replace('%', '')) : +v;
  if (isNaN(n)) return '-';
  return (n >= 0 ? '+' : '') + n.toFixed(decimals) + '%';
}

function fmtUSD(v) {
  if (v == null) return '-';
  return '$' + (+v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function fmtPrice(v, decimals = 2) {
  if (v == null || v === '') return '-';
  const n = typeof v === 'string' ? parseFloat(v) : v;
  if (isNaN(n)) return '-';
  return n.toLocaleString('en-US', { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
}

function fmtTS(ms) {
  if (!ms) return '-';
  return new Date(ms).toLocaleString();
}

function fmtTime(ms) {
  if (!ms) return '-';
  return new Date(ms).toLocaleTimeString('en-US', { hour12: false });
}

function fmtAgo(seconds) {
  if (seconds == null) return '-';
  if (seconds < 60) return Math.floor(seconds) + 's ago';
  if (seconds < 3600) return Math.floor(seconds / 60) + 'm ago';
  if (seconds < 86400) return Math.floor(seconds / 3600) + 'h ago';
  return Math.floor(seconds / 86400) + 'd ago';
}

function fmtDuration(seconds) {
  if (seconds == null) return '-';
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (d > 0) return d + 'd ' + h + 'h ' + m + 'm';
  if (h > 0) return h + 'h ' + m + 'm';
  return m + 'm ' + s + 's';
}

function pnlClass(v) {
  const n = typeof v === 'string' ? parseFloat(v) : +v;
  return n > 0 ? 'text-green' : n < 0 ? 'text-red' : 'text-muted';
}

function stateClass(s) {
  return (s || '').toLowerCase();
}

function sevClass(s) {
  const m = { critical: 'fail', error: 'fail', warning: 'warn', info: 'pass' };
  return m[(s || '').toLowerCase()] || 'pass';
}

function riskBarClass(pct) {
  if (pct == null) return 'pass';
  if (pct >= 100) return 'fail';
  if (pct >= 70) return 'warn';
  return 'pass';
}

// ═══════════════════════════════════════════════════════════════════════════════
// 3. WebSocket Manager
// ═══════════════════════════════════════════════════════════════════════════════

class WSManager {
  constructor() {
    this.ws = null;
    this.retryDelay = 1000;
    this.pingTimer = null;
    this.onSnapshotCb = null;
    this.onEventCb = null;
  }

  connect() {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) return;
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    const url = proto + '://' + location.host + '/ws';
    this.ws = new WebSocket(url);

    this.ws.onopen = () => {
      store.wsConnected = true;
      this.retryDelay = 1000;
      this._startPing();
    };

    this.ws.onclose = () => {
      store.wsConnected = false;
      this._stopPing();
      setTimeout(() => this.connect(), this.retryDelay);
      this.retryDelay = Math.min(this.retryDelay * 2, 30000);
    };

    this.ws.onerror = () => {
      store.wsConnected = false;
    };

    this.ws.onmessage = (e) => {
      try {
        const msg = JSON.parse(e.data);
        if (msg.type === 'snapshot' && this.onSnapshotCb) {
          this.onSnapshotCb(msg);
        } else if (msg.type === 'event' && this.onEventCb) {
          this.onEventCb(msg);
        }
      } catch { /* ignore */ }
    };
  }

  disconnect() {
    this._stopPing();
    if (this.ws) { this.ws.close(); this.ws = null; }
    store.wsConnected = false;
  }

  onSnapshot(cb) { this.onSnapshotCb = cb; }
  onEvent(cb) { this.onEventCb = cb; }

  _startPing() {
    this._stopPing();
    this.pingTimer = setInterval(() => {
      if (this.ws && this.ws.readyState === WebSocket.OPEN) {
        this.ws.send(JSON.stringify({ type: 'ping' }));
      }
    }, 20000);
  }

  _stopPing() {
    if (this.pingTimer) { clearInterval(this.pingTimer); this.pingTimer = null; }
  }
}

const wsManager = new WSManager();

// ═══════════════════════════════════════════════════════════════════════════════
// 4. Global Reactive Store
// ═══════════════════════════════════════════════════════════════════════════════

const store = reactive({
  // Auth
  authenticated: !!localStorage.getItem('ztrade_api_key'),
  loginKey: '',
  loginError: '',

  // Navigation
  page: location.hash.slice(2) || 'dashboard',

  // Node context
  currentExchange: localStorage.getItem('ztrade_exchange') || 'binance',
  currentMode: localStorage.getItem('ztrade_mode') || 'live',
  nodes: [],

  // WebSocket
  wsConnected: false,
  wsSnapshot: null,

  // Portfolio
  portfolio: { total_equity: '0', unrealized_pnl: '0', realized_pnl_today: '0', positions_count: 0, margin_usage_pct: '0%', daily_pnl_pct: '0%' },

  // Positions
  positions: [],

  // Orders
  orders: [],

  // Risk
  riskStatus: null,

  // Alerts
  alerts: [],
  alertsTotal: 0,

  // Decisions
  decisionTraces: [],
  decisionTotal: 0,
  decisionTimeline: null,
  decisionStrategyStats: [],
  wsDecisionEvents: [],  // Real-time decision events from WebSocket

  // Strategies
  strategies: [],

  // Market
  marketSymbols: [],
  marketCandles: [],

  // Audit
  auditEntries: [],

  // Backtest
  bt: { strategy: 'ma_cross', instrument_id: 'BTCUSDT', interval: '1m', start: '2024-01-01', end: '2024-06-01', balance: 10000, leverage: 10 },
  btResult: null,
  btRunning: false,
  btError: null,

  // Config
  runtimeConfig: null,
  configEdits: {},
  configSaving: false,

  // AI
  aiStatus: null,
  aiDecisions: [],
  aiAuditLog: [],

  // Logs
  logs: [],

  // Confirm dialog
  confirm: { show: false, title: '', msg: '', ok: null },

  // Command loading
  cmdLoading: {},

  // Poll timer
  _pollTimer: null,

  // Toast notifications
  toasts: [],

  // Show toast notification
  showToast(title, message, type = 'info', duration = 5000) {
    const id = Date.now();
    this.toasts.unshift({ id, title, message, type, duration });
    setTimeout(() => {
      const idx = this.toasts.findIndex(t => t.id === id);
      if (idx !== -1) this.toasts.splice(idx, 1);
    }, duration);
  },

  // Dismiss toast
  dismissToast(id) {
    const idx = this.toasts.findIndex(t => t.id === id);
    if (idx !== -1) this.toasts.splice(idx, 1);
  },
});

// ═══════════════════════════════════════════════════════════════════════════════
// 5. ECharts Helpers
// ═══════════════════════════════════════════════════════════════════════════════

function makeEquityChart(el, curve) {
  if (!el || !window.echarts || !curve || curve.length === 0) return null;
  const chart = echarts.init(el, 'dark');
  const times = curve.map(([ts]) => new Date(ts).toLocaleDateString());
  const values = curve.map(([, v]) => (+v).toFixed(2));
  chart.setOption({
    backgroundColor: 'transparent',
    grid: { left: 60, right: 20, top: 20, bottom: 30 },
    tooltip: { trigger: 'axis', formatter: p => p[0].name + '<br/>$' + (+p[0].value).toLocaleString() },
    xAxis: { type: 'category', data: times, axisLine: { lineStyle: { color: '#1c2e48' } }, axisLabel: { color: '#435570', fontSize: 10 } },
    yAxis: { type: 'value', axisLabel: { color: '#435570', fontSize: 10, formatter: v => '$' + (+v).toLocaleString() }, splitLine: { lineStyle: { color: '#1c2e48', type: 'dashed' } } },
    series: [{
      data: values, type: 'line', smooth: true, symbol: 'none',
      lineStyle: { color: '#3b82f6', width: 2 },
      areaStyle: { color: { type: 'linear', x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: 'rgba(59,130,246,.25)' }, { offset: 1, color: 'rgba(59,130,246,0)' }] } },
    }],
  });
  window.addEventListener('resize', () => chart.resize());
  return chart;
}

function makeDrawdownChart(el, curve) {
  if (!el || !window.echarts || !curve || curve.length < 2) return;
  const chart = echarts.init(el, 'dark');
  let peak = +curve[0][1];
  const drawdowns = curve.map(([ts, v]) => {
    const val = +v;
    if (val > peak) peak = val;
    const dd = peak > 0 ? ((peak - val) / peak * 100).toFixed(2) : 0;
    return [new Date(ts).toLocaleDateString(), -Math.abs(+dd)];
  });
  chart.setOption({
    backgroundColor: 'transparent',
    grid: { left: 60, right: 20, top: 20, bottom: 30 },
    tooltip: { trigger: 'axis', formatter: p => p[0].name + '<br/>DD: ' + p[0].value + '%' },
    xAxis: { type: 'category', data: drawdowns.map(d => d[0]), axisLabel: { color: '#435570', fontSize: 10 }, axisLine: { lineStyle: { color: '#1c2e48' } } },
    yAxis: { type: 'value', axisLabel: { color: '#435570', fontSize: 10, formatter: v => v + '%' }, splitLine: { lineStyle: { color: '#1c2e48', type: 'dashed' } } },
    series: [{
      data: drawdowns.map(d => d[1]), type: 'line', smooth: true, symbol: 'none',
      lineStyle: { color: '#ef4444', width: 1.5 },
      areaStyle: { color: 'rgba(239,68,68,.15)' },
    }],
  });
  window.addEventListener('resize', () => chart.resize());
}

function makeCandleChart(el, candles) {
  if (!el || !window.echarts || !candles || candles.length === 0) return null;
  const chart = echarts.init(el, 'dark');
  const dates = candles.map(c => {
    const d = new Date(c.ts_open);
    return d.toLocaleDateString() + ' ' + d.toLocaleTimeString('en-US', { hour12: false, hour: '2-digit', minute: '2-digit' });
  });
  const ohlc = candles.map(c => [+c.open, +c.close, +c.low, +c.high]);
  const volumes = candles.map(c => +c.volume);
  const volColors = candles.map(c => +c.close >= +c.open ? 'rgba(16,185,129,.6)' : 'rgba(239,68,68,.6)');

  chart.setOption({
    backgroundColor: 'transparent',
    animation: false,
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'cross', crossStyle: { color: '#435570' } },
      backgroundColor: 'rgba(10,18,32,.9)',
      borderColor: '#1c2e48',
      textStyle: { color: '#c5d0dc', fontSize: 11 },
      formatter: function(params) {
        const i = params[0].dataIndex;
        const c = candles[i];
        if (!c) return '';
        const chg = ((+c.close - +c.open) / +c.open * 100).toFixed(2);
        const color = +c.close >= +c.open ? '#10b981' : '#ef4444';
        return '<div style="font-size:11px;line-height:1.8">'
          + '<div style="color:#7a91b4;margin-bottom:4px">' + dates[i] + '</div>'
          + '<div>O: <b>' + fmtPrice(c.open) + '</b></div>'
          + '<div>H: <b style="color:#10b981">' + fmtPrice(c.high) + '</b></div>'
          + '<div>L: <b style="color:#ef4444">' + fmtPrice(c.low) + '</b></div>'
          + '<div>C: <b style="color:' + color + '">' + fmtPrice(c.close) + '</b> (' + (chg >= 0 ? '+' : '') + chg + '%)</div>'
          + '<div>V: <b>' + (+c.volume).toLocaleString() + '</b></div>'
          + '</div>';
      },
    },
    axisPointer: { link: [{ xAxisIndex: 'all' }] },
    grid: [
      { left: 60, right: 20, top: 20, bottom: '30%' },
      { left: 60, right: 20, top: '75%', bottom: 30 },
    ],
    xAxis: [
      {
        type: 'category', data: dates, gridIndex: 0,
        axisLine: { lineStyle: { color: '#1c2e48' } },
        axisLabel: { show: false },
        axisTick: { show: false },
      },
      {
        type: 'category', data: dates, gridIndex: 1,
        axisLine: { lineStyle: { color: '#1c2e48' } },
        axisLabel: { color: '#435570', fontSize: 9 },
      },
    ],
    yAxis: [
      {
        scale: true, gridIndex: 0,
        splitLine: { lineStyle: { color: '#1c2e48', type: 'dashed' } },
        axisLabel: { color: '#435570', fontSize: 10, formatter: v => fmtPrice(v) },
      },
      {
        scale: true, gridIndex: 1,
        splitLine: { lineStyle: { color: '#1c2e48', type: 'dashed' } },
        axisLabel: { color: '#435570', fontSize: 10, formatter: v => v >= 1e6 ? (v / 1e6).toFixed(1) + 'M' : v >= 1e3 ? (v / 1e3).toFixed(0) + 'K' : v },
      },
    ],
    dataZoom: [
      { type: 'inside', xAxisIndex: [0, 1], start: Math.max(0, 100 - 2000 / candles.length * 100), end: 100 },
      { type: 'slider', xAxisIndex: [0, 1], bottom: 4, height: 18, borderColor: '#1c2e48', fillerColor: 'rgba(59,130,246,.15)', handleStyle: { color: '#3b82f6' }, textStyle: { color: '#435570', fontSize: 9 } },
    ],
    series: [
      {
        name: 'K-Line', type: 'candlestick', data: ohlc, xAxisIndex: 0, yAxisIndex: 0,
        itemStyle: {
          color: '#10b981', color0: '#ef4444',
          borderColor: '#10b981', borderColor0: '#ef4444',
        },
      },
      {
        name: 'Volume', type: 'bar', data: volumes.map((v, i) => ({ value: v, itemStyle: { color: volColors[i] } })),
        xAxisIndex: 1, yAxisIndex: 1,
      },
    ],
  });
  window.addEventListener('resize', () => chart.resize());
  return chart;
}

function makeTimelineChart(el, data) {
  if (!el || !window.echarts || !data || !data.buckets || data.buckets.length === 0) return;
  const chart = echarts.init(el, 'dark');
  const times = data.buckets.map(b => new Date(b.timestamp_ms).toLocaleTimeString());
  chart.setOption({
    backgroundColor: 'transparent',
    grid: { left: 50, right: 20, top: 30, bottom: 30 },
    legend: { data: ['Approved', 'Denied', 'Reduced'], textStyle: { color: '#7a91b4', fontSize: 10 }, top: 0 },
    tooltip: { trigger: 'axis' },
    xAxis: { type: 'category', data: times, axisLabel: { color: '#435570', fontSize: 10 }, axisLine: { lineStyle: { color: '#1c2e48' } } },
    yAxis: { type: 'value', axisLabel: { color: '#435570', fontSize: 10 }, splitLine: { lineStyle: { color: '#1c2e48', type: 'dashed' } } },
    series: [
      { name: 'Approved', type: 'bar', stack: 'total', data: data.buckets.map(b => b.approved), itemStyle: { color: '#10b981' } },
      { name: 'Denied', type: 'bar', stack: 'total', data: data.buckets.map(b => b.denied), itemStyle: { color: '#ef4444' } },
      { name: 'Reduced', type: 'bar', stack: 'total', data: data.buckets.map(b => b.reduced), itemStyle: { color: '#f59e0b' } },
    ],
  });
  window.addEventListener('resize', () => chart.resize());
}

// ═══════════════════════════════════════════════════════════════════════════════
// 6. Navigation Items
// ═══════════════════════════════════════════════════════════════════════════════

const NAV_ITEMS = [
  { section: 'MONITOR' },
  { key: 'dashboard', label: '运维监控', icon: '&#9635;' },
  { key: 'risk',      label: '风险大脑', icon: '&#9888;' },
  { section: 'TRADING' },
  { key: 'positions', label: '仓位管理', icon: '&#9733;' },
  { key: 'decisions', label: '决策实验室', icon: '&#9881;' },
  { section: 'ANALYSIS' },
  { key: 'strategies', label: '策略管理', icon: '&#9874;' },
  { key: 'market',    label: '实时行情', icon: '&#9672;' },
  { key: 'backtest',  label: '回测', icon: '&#8635;' },
  { section: 'SYSTEM' },
  { key: 'alerts',    label: '告警中心', icon: '&#9872;' },
  { key: 'audit',     label: '审计日志', icon: '&#9782;' },
  { key: 'settings',  label: '配置管理', icon: '&#9881;' },
];

// ═══════════════════════════════════════════════════════════════════════════════
// 7. Page Components
// ═══════════════════════════════════════════════════════════════════════════════

// ── Dashboard ─────────────────────────────────────────────────────────────────

const DashboardPage = defineComponent({
  name: 'DashboardPage',
  setup() {
    const chartRef = ref(null);
    onMounted(() => {
      if (store.portfolio.equity_curve) {
        nextTick(() => makeEquityChart(chartRef.value, store.portfolio.equity_curve));
      }
    });
    return { store, chartRef, fmtUSD, fmtPct, fmtDuration, fmtAgo, stateClass, pnlClass };
  },
  template: `
    <div>
      <div class="page-header">
        <div class="page-title">运维监控中枢</div>
        <div class="page-sub">OpsMonitor</div>
      </div>

      <!-- Stat Cards -->
      <div class="grid-4">
        <div class="stat-card card-hover animate-fade-in-up">
          <div class="stat-label">TOTAL EQUITY</div>
          <div class="stat-value">{{ fmtUSD(store.portfolio.total_equity) }}</div>
          <div class="stat-sub">{{ store.positions.length }} positions</div>
        </div>
        <div class="stat-card card-hover animate-fade-in-up animate-delay-1">
          <div class="stat-label">UNREALIZED PNL</div>
          <div class="stat-value" :class="pnlClass(store.portfolio.unrealized_pnl)">{{ fmtUSD(store.portfolio.unrealized_pnl) }}</div>
          <div class="stat-sub">{{ store.portfolio.daily_pnl_pct || '0%' }} today</div>
        </div>
        <div class="stat-card card-hover animate-fade-in-up animate-delay-2">
          <div class="stat-label">RUNNING NODES</div>
          <div class="stat-value">{{ store.nodes.filter(n => n.state === 'RUNNING').length }} / {{ store.nodes.length }}</div>
          <div class="stat-sub">{{ store.wsConnected ? 'WS Connected' : 'WS Disconnected' }}</div>
        </div>
        <div class="stat-card card-hover animate-fade-in-up animate-delay-3">
          <div class="stat-label">MARGIN USAGE</div>
          <div class="stat-value">{{ store.portfolio.margin_usage_pct || '0%' }}</div>
          <div class="stat-sub">Margin utilization</div>
        </div>
      </div>

      <!-- Node Cards -->
      <div class="card" style="margin-bottom:16px">
        <div class="card-title">TRADING NODES</div>
        <div v-if="store.nodes.length === 0" class="empty"><span class="spinner" style="margin-right:6px"></span> Waiting for node data...</div>
        <div v-for="node in store.nodes" :key="node.node_id" class="node-card">
          <div class="node-card-header">
            <span class="dot" :class="stateClass(node.state)"></span>
            <span class="node-name">{{ node.exchange }}</span>
            <span class="badge" :class="stateClass(node.state)">{{ node.state }}</span>
            <span class="node-mode">{{ node.mode }}</span>
            <span v-if="node.risk_state" class="badge" :class="node.risk_state === 'HALTED' ? 'halted' : 'ready'" style="margin-left:8px">{{ node.risk_state }}</span>
            <span class="node-hb">{{ node.uptime_s ? fmtDuration(node.uptime_s) : '-' }} uptime</span>
          </div>
          <div class="conn-grid">
            <div class="conn-item"><span class="dot" :class="node.connections && node.connections.market_ws === 'connected' ? 'running' : 'stopped'" style="width:5px;height:5px"></span> Market WS</div>
            <div class="conn-item"><span class="dot" :class="node.connections && node.connections.private_ws === 'connected' ? 'running' : 'stopped'" style="width:5px;height:5px"></span> Private WS</div>
            <div class="conn-item"><span class="dot" :class="node.connections && node.connections.redis === 'connected' ? 'running' : 'stopped'" style="width:5px;height:5px"></span> Redis</div>
          </div>
          <div style="font-size:11px;color:var(--text-muted)">
            Symbols: {{ (node.symbols || []).join(', ') || 'none' }}
            <span v-if="node.active_positions != null" style="margin-left:12px">Positions: {{ node.active_positions }}</span>
          </div>
        </div>
      </div>

      <!-- Positions Summary + Equity Chart -->
      <div class="grid-2">
        <div class="card">
          <div class="card-title">OPEN POSITIONS</div>
          <div v-if="store.positions.length === 0" class="empty">No open positions</div>
          <div class="table-wrap" v-else>
            <table>
              <thead><tr><th>Symbol</th><th>Side</th><th>Qty</th><th>Entry</th><th>PnL</th></tr></thead>
              <tbody>
                <tr v-for="p in store.positions.slice(0, 10)" :key="p.position_id">
                  <td>{{ p.instrument_id }}</td>
                  <td><span class="badge" :class="(p.side||'').toLowerCase()">{{ p.side }}</span></td>
                  <td>{{ p.quantity }}</td>
                  <td>{{ fmtPrice(p.avg_entry_price) }}</td>
                  <td :class="pnlClass(p.unrealized_pnl)">{{ fmtUSD(p.unrealized_pnl) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <div class="card">
          <div class="card-title">EQUITY CURVE</div>
          <div ref="chartRef" class="chart-box"></div>
        </div>
      </div>

      <!-- Real-time Decision Events -->
      <div class="card" style="margin-top:16px">
        <div class="card-title" style="display:flex;align-items:center;justify-content:space-between">
          REAL-TIME DECISION STREAM
          <div style="display:flex;align-items:center;gap:8px">
            <span class="badge" :class="store.wsConnected ? 'pass' : 'fail'">{{ store.wsConnected ? 'LIVE' : 'DISCONNECTED' }}</span>
            <button class="btn btn-ghost btn-sm" @click="store.wsDecisionEvents = []">Clear</button>
          </div>
        </div>
        <div class="log-stream" style="max-height:200px">
          <div v-for="(evt, i) in store.wsDecisionEvents.slice(0, 50)" :key="i" class="log-line" :class="{ 'flash-new': i === 0 }">
            <span class="log-ts">{{ fmtTime(evt.ts) }}</span>
            <span :class="'event-badge event-' + evt.type">{{ evt.type.toUpperCase() }}</span>
            <span class="log-msg" v-if="evt.type === 'signal'">
              {{ evt.data.direction }} {{ evt.data.symbol }} from {{ evt.data.strategy_name }}
            </span>
            <span class="log-msg" v-else-if="evt.type === 'risk'">
              {{ evt.data.decision }} - {{ evt.data.reason || (evt.data.triggered_rules || []).join(', ') }}
            </span>
            <span class="log-msg" v-else-if="evt.type === 'intent'">
              Intent {{ evt.data.status }} for {{ evt.data.symbol }}
            </span>
            <span class="log-msg" v-else>
              {{ JSON.stringify(evt.data).slice(0, 60) }}
            </span>
          </div>
          <div v-if="store.wsDecisionEvents.length === 0" class="empty">Waiting for decision events...</div>
        </div>
      </div>

      <!-- Log Stream -->
      <div class="card" style="margin-top:16px">
        <div class="card-title" style="display:flex;align-items:center;justify-content:space-between">
          EVENT LOG
          <button class="btn btn-ghost btn-sm" @click="store.logs = []">Clear</button>
        </div>
        <div class="log-stream">
          <div v-for="(l, i) in store.logs.slice(0, 100)" :key="i" class="log-line">
            <span class="log-ts">{{ l.ts }}</span>
            <span :class="'log-lvl-' + l.level">{{ l.level }}</span>
            <span class="log-msg"> {{ l.msg }}</span>
          </div>
          <div v-if="store.logs.length === 0" class="empty">No events yet</div>
        </div>
      </div>
    </div>
  `,
});

// ── Positions Page ────────────────────────────────────────────────────────────

const PositionsPage = defineComponent({
  name: 'PositionsPage',
  setup() {
    const selectedPosition = ref(null);
    const positionDecision = ref(null);
    const loadingDecision = ref(false);

    async function viewDecision(p) {
      if (!p.signal_id) {
        alert('No signal_id associated with this position');
        return;
      }
      selectedPosition.value = p;
      loadingDecision.value = true;
      positionDecision.value = null;
      try {
        const res = await get('/decisions/traces/' + p.signal_id + '/full');
        positionDecision.value = res.data || res;
      } catch (e) {
        alert('Failed to load decision: ' + e.message);
      } finally {
        loadingDecision.value = false;
      }
    }

    function closeDecision() {
      selectedPosition.value = null;
      positionDecision.value = null;
    }

    function navigateToDecisions(signalId) {
      closeDecision();
      location.hash = '#/decisions';
      // The DecisionsPage will load and can show the specific trace
    }

    return { store, fmtUSD, fmtPrice, fmtPct, pnlClass, fmtTime, selectedPosition, positionDecision, loadingDecision, viewDecision, closeDecision, navigateToDecisions };
  },
  template: `
    <div>
      <div class="page-header">
        <div class="page-title">仓位管理</div>
        <div class="page-sub">PositionLife</div>
      </div>

      <!-- Summary -->
      <div class="grid-3" style="margin-bottom:16px">
        <div class="stat-card">
          <div class="stat-label">OPEN POSITIONS</div>
          <div class="stat-value">{{ store.positions.length }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">TOTAL UNREALIZED PNL</div>
          <div class="stat-value" :class="pnlClass(store.portfolio.unrealized_pnl)">{{ fmtUSD(store.portfolio.unrealized_pnl) }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">MARGIN USAGE</div>
          <div class="stat-value">{{ store.portfolio.margin_usage_pct || '0%' }}</div>
        </div>
      </div>

      <!-- Positions Table -->
      <div class="card">
        <div class="card-title">ALL POSITIONS</div>
        <div v-if="store.positions.length === 0" class="empty">No open positions</div>
        <div class="table-wrap" v-else style="overflow-x:auto">
          <table>
            <thead>
              <tr>
                <th>Symbol</th><th>Strategy</th><th>Side</th><th>Qty</th>
                <th>Entry</th><th>Current</th><th>PnL</th><th>PnL %</th>
                <th>Signal ID</th><th>TP</th><th>SL</th><th>Actions</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="p in store.positions" :key="p.position_id">
                <td>{{ p.instrument_id }}</td>
                <td style="color:var(--text-secondary)">{{ p.strategy_id }}</td>
                <td><span class="badge" :class="(p.side||'').toLowerCase()">{{ p.side }}</span></td>
                <td>{{ p.quantity }}</td>
                <td>{{ fmtPrice(p.avg_entry_price) }}</td>
                <td>{{ fmtPrice(p.current_price) }}</td>
                <td :class="pnlClass(p.unrealized_pnl)">{{ fmtUSD(p.unrealized_pnl) }}</td>
                <td :class="pnlClass(p.unrealized_pnl)">{{ p.unrealized_pnl_pct || '-' }}</td>
                <td>
                  <button v-if="p.signal_id" class="btn btn-ghost btn-sm signal-link" @click="viewDecision(p)" title="View decision trace">
                    {{ p.signal_id.slice(0, 8) }}...
                  </button>
                  <span v-else class="text-muted">-</span>
                </td>
                <td>{{ p.bracket && p.bracket.tp_price ? fmtPrice(p.bracket.tp_price) : '-' }}</td>
                <td>{{ p.bracket && p.bracket.sl_price ? fmtPrice(p.bracket.sl_price) : (p.stop_loss ? fmtPrice(p.stop_loss) : '-') }}</td>
                <td>
                  <button class="btn btn-danger btn-sm" @click="$emit('close-position', p)">Close</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <!-- Position Decision Detail Modal -->
      <div v-if="selectedPosition" class="modal-overlay" @click="closeDecision">
        <div class="modal-content" @click.stop style="max-width:700px">
          <div class="modal-header">
            <h3>Position Decision Trace</h3>
            <button class="btn btn-ghost" @click="closeDecision">×</button>
          </div>
          <div class="modal-body">
            <div v-if="loadingDecision" class="empty">Loading decision trace...</div>
            <div v-else-if="!positionDecision" class="empty">No decision data found</div>
            <div v-else>
              <!-- Position Info -->
              <div class="detail-section">
                <h4>Position Info</h4>
                <p><strong>Symbol:</strong> {{ selectedPosition.instrument_id }}</p>
                <p><strong>Strategy:</strong> {{ selectedPosition.strategy_id }}</p>
                <p><strong>Side:</strong> {{ selectedPosition.side }} | <strong>Qty:</strong> {{ selectedPosition.quantity }}</p>
                <p><strong>Entry Price:</strong> {{ fmtPrice(selectedPosition.avg_entry_price) }}</p>
                <p v-if="selectedPosition.signal_id"><strong>Signal ID:</strong> <code>{{ selectedPosition.signal_id }}</code></p>
              </div>

              <!-- Signal Trace -->
              <div v-if="positionDecision.signal_trace" class="detail-section">
                <h4>Signal Generation</h4>
                <p><strong>Time:</strong> {{ fmtTime(positionDecision.signal_trace.timestamp_ms) }}</p>
                <p><strong>Direction:</strong> <span class="badge" :class="positionDecision.signal_trace.direction === 'LONG' ? 'long' : 'short'">{{ positionDecision.signal_trace.direction }}</span></p>
                <p><strong>Source:</strong> {{ positionDecision.signal_trace.source }}</p>
                <p v-if="positionDecision.signal_trace.reason_text"><strong>Reason:</strong> {{ positionDecision.signal_trace.reason_text }}</p>
              </div>

              <!-- Risk Check -->
              <div v-if="positionDecision.risk_check_trace" class="detail-section">
                <h4>Risk Check</h4>
                <p>
                  <strong>Decision:</strong>
                  <span class="badge" :class="positionDecision.risk_check_trace.final_decision === 'APPROVED' ? 'pass' : (positionDecision.risk_check_trace.final_decision === 'DENIED' ? 'fail' : 'warn')">
                    {{ positionDecision.risk_check_trace.final_decision }}
                  </span>
                </p>
                <p v-if="positionDecision.risk_check_trace.reject_reason"><strong>Reject Reason:</strong> <span class="text-red">{{ positionDecision.risk_check_trace.reject_reason }}</span></p>
                <p v-if="positionDecision.risk_check_trace.triggered_rules && positionDecision.risk_check_trace.triggered_rules.length > 0">
                  <strong>Triggered Rules:</strong>
                  <span v-for="rule in positionDecision.risk_check_trace.triggered_rules" :key="rule" class="rule-tag tag-fail" style="margin-right:4px">{{ rule }}</span>
                </p>
                <p><strong>Original Qty:</strong> {{ positionDecision.risk_check_trace.original_quantity }} → <strong>Final Qty:</strong> {{ positionDecision.risk_check_trace.final_quantity }}</p>
              </div>

              <!-- Order Intent -->
              <div v-if="positionDecision.order_intent" class="detail-section">
                <h4>Order Execution</h4>
                <p><strong>Intent ID:</strong> {{ positionDecision.order_intent.intent_id }}</p>
                <p><strong>Status:</strong> <span class="badge" :class="positionDecision.order_intent.status === 'FILLED' ? 'filled' : 'accepted'">{{ positionDecision.order_intent.status }}</span></p>
                <p><strong>Requested Qty:</strong> {{ positionDecision.order_intent.requested_qty }} | <strong>Approved Qty:</strong> {{ positionDecision.order_intent.approved_qty }}</p>
                <p v-if="positionDecision.order_intent.entry_price"><strong>Entry Price:</strong> {{ positionDecision.order_intent.entry_price }}</p>
              </div>

              <!-- Actions -->
              <div class="detail-section" style="border-top:1px solid var(--border);padding-top:16px;margin-top:16px">
                <button class="btn btn-primary" @click="navigateToDecisions(selectedPosition.signal_id)">View in Decision Lab →</button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  `,
});

// ── Risk Page ─────────────────────────────────────────────────────────────────

const RiskPage = defineComponent({
  name: 'RiskPage',
  setup() {
    const loading = ref(false);

    async function loadRisk() {
      loading.value = true;
      try {
        store.riskStatus = await get('/risk/' + store.currentExchange + '?mode=' + store.currentMode);
      } catch (e) {
        addLog('ERROR', 'Risk load failed: ' + e.message);
      } finally {
        loading.value = false;
      }
    }

    async function emergencyStop() {
      store.confirm = {
        show: true,
        title: 'EMERGENCY STOP',
        msg: 'This will HALT the risk engine and pause all trading. Are you sure?',
        ok: async () => {
          store.confirm.show = false;
          try {
            await post('/risk/' + store.currentExchange + '/emergency?mode=' + store.currentMode, { reason: 'Manual emergency stop from UI' });
            addLog('WARN', 'Emergency stop initiated');
            await loadRisk();
          } catch (e) {
            addLog('ERROR', 'Emergency stop failed: ' + e.message);
          }
        },
      };
    }

    async function resumeTrading() {
      store.confirm = {
        show: true,
        title: 'Resume Trading',
        msg: 'Resume from HALTED state? Trading will restart.',
        ok: async () => {
          store.confirm.show = false;
          try {
            await post('/risk/' + store.currentExchange + '/resume?mode=' + store.currentMode, { reason: 'Manual resume from UI', confirm: 'CONFIRM' });
            addLog('INFO', 'Resume command sent');
            await loadRisk();
          } catch (e) {
            addLog('ERROR', 'Resume failed: ' + e.message);
          }
        },
      };
    }

    onMounted(() => loadRisk());

    return { store, loading, loadRisk, emergencyStop, resumeTrading, fmtPct, pnlClass, riskBarClass };
  },
  template: `
    <div>
      <div class="page-header">
        <div class="page-title">风险合规大脑</div>
        <div class="page-sub">RiskBrain</div>
        <div style="margin-left:auto" class="btn-group">
          <button class="btn btn-ghost btn-sm" @click="loadRisk"><span v-if="loading" class="spinner"></span> Refresh</button>
          <button v-if="store.riskStatus && store.riskStatus.engine_state !== 'HALTED'" class="btn btn-danger btn-sm" @click="emergencyStop">Emergency Stop</button>
          <button v-if="store.riskStatus && store.riskStatus.engine_state === 'HALTED'" class="btn btn-warn btn-sm" @click="resumeTrading">Resume Trading</button>
        </div>
      </div>

      <!-- Engine State Banner -->
      <div v-if="store.riskStatus" class="card" style="margin-bottom:16px">
        <div style="display:flex;align-items:center;gap:16px">
          <div>
            <span class="badge" :class="store.riskStatus.engine_state === 'HALTED' ? 'halted' : 'ready'" style="font-size:14px;padding:6px 16px">
              {{ store.riskStatus.engine_state }}
            </span>
          </div>
          <div class="stat-card" style="flex:1;margin:0">
            <div class="stat-label">DAILY PNL</div>
            <div class="stat-value" :class="pnlClass(store.riskStatus.daily_pnl_pct)" style="font-size:18px">{{ fmtPct(store.riskStatus.daily_pnl_pct) }}</div>
          </div>
          <div class="stat-card" style="flex:1;margin:0">
            <div class="stat-label">MARGIN USAGE</div>
            <div class="stat-value" style="font-size:18px">{{ fmtPct(store.riskStatus.margin_usage_pct) }}</div>
          </div>
        </div>
      </div>

      <!-- Rule Cards -->
      <div class="card" v-if="store.riskStatus">
        <div class="card-title">RISK RULES (R1-R8)</div>
        <div v-for="rule in store.riskStatus.rules" :key="rule.rule_id" class="risk-rule">
          <span class="badge" :class="(rule.status || 'pass').toLowerCase()" style="width:50px;text-align:center">{{ rule.status }}</span>
          <span class="risk-rule-name">{{ rule.rule_id }} - {{ rule.name }}</span>
          <div class="progress-bar">
            <div class="progress-fill" :class="riskBarClass(rule.usage_pct)" :style="{ width: Math.min(rule.usage_pct || 0, 100) + '%' }"></div>
          </div>
          <span class="risk-rule-value" :class="riskBarClass(rule.usage_pct) === 'fail' ? 'text-red' : ''">{{ rule.usage_pct != null ? rule.usage_pct + '%' : 'N/A' }}</span>
        </div>
      </div>

      <div v-if="!store.riskStatus && !loading" class="empty">No risk data available. Select a running node.</div>
    </div>
  `,
});

// ── Decisions Page ────────────────────────────────────────────────────────────

const DecisionsPage = defineComponent({
  name: 'DecisionsPage',
  setup() {
    const loading = ref(false);
    const filters = reactive({ symbol: '', strategy: '', limit: 50 });
    const timelineRef = ref(null);
    const selectedTrace = ref(null);

    function showTraceDetail(trace) {
      selectedTrace.value = trace;
    }

    async function loadTraces() {
      loading.value = true;
      try {
        let qs = '?limit=' + filters.limit;
        if (filters.symbol) qs += '&symbol=' + encodeURIComponent(filters.symbol);
        if (filters.strategy) qs += '&strategy=' + encodeURIComponent(filters.strategy);
        const res = await get('/decisions/traces' + qs);
        store.decisionTraces = res.items || res || [];
        store.decisionTotal = res.total || store.decisionTraces.length;
      } catch (e) {
        addLog('ERROR', 'Decision traces load failed: ' + e.message);
      } finally {
        loading.value = false;
      }
    }

    async function loadTimeline() {
      try {
        const data = await get('/decisions/stats/timeline?granularity=1h');
        if (data && typeof data === 'object' && Array.isArray(data.buckets)) {
          store.decisionTimeline = data;
          nextTick(() => makeTimelineChart(timelineRef.value, data));
        }
      } catch { /* silent */ }
    }

    async function loadStrategyStats() {
      try {
        const data = await get('/decisions/stats/by-strategy');
        store.decisionStrategyStats = data.strategies || [];
      } catch { /* silent */ }
    }

    onMounted(() => {
      loadTraces();
      loadTimeline();
      loadStrategyStats();
    });

    return { store, loading, filters, timelineRef, loadTraces, fmtTS, fmtTime, selectedTrace, showTraceDetail };
  },
  template: `
    <div>
      <div class="page-header">
        <div class="page-title">决策实验室</div>
        <div class="page-sub">DecisionLab</div>
      </div>

      <!-- Filters -->
      <div class="card" style="margin-bottom:16px">
        <div class="form-row cols-4">
          <div class="form-group">
            <label class="form-label">Symbol</label>
            <input v-model="filters.symbol" placeholder="e.g. BTCUSDT" @keyup.enter="loadTraces" />
          </div>
          <div class="form-group">
            <label class="form-label">Strategy</label>
            <input v-model="filters.strategy" placeholder="e.g. ma_cross" @keyup.enter="loadTraces" />
          </div>
          <div class="form-group">
            <label class="form-label">Limit</label>
            <select v-model.number="filters.limit">
              <option :value="20">20</option>
              <option :value="50">50</option>
              <option :value="100">100</option>
              <option :value="200">200</option>
            </select>
          </div>
          <div class="form-group" style="justify-content:flex-end">
            <button class="btn btn-primary btn-sm" @click="loadTraces" style="margin-top:auto">
              <span v-if="loading" class="spinner"></span> Search
            </button>
          </div>
        </div>
      </div>

      <!-- Timeline Chart -->
      <div class="card" style="margin-bottom:16px">
        <div class="card-title">DECISION TIMELINE</div>
        <div ref="timelineRef" class="chart-box-sm"></div>
      </div>

      <!-- Strategy Stats -->
      <div v-if="store.decisionStrategyStats.length > 0" class="card" style="margin-bottom:16px">
        <div class="card-title">BY STRATEGY</div>
        <div class="table-wrap">
          <table>
            <thead><tr><th>Strategy</th><th>Total</th><th>Approved</th><th>Denied</th><th>Reduced</th><th>Approval %</th></tr></thead>
            <tbody>
              <tr v-for="s in store.decisionStrategyStats" :key="s.strategy_name">
                <td>{{ s.strategy_name }}</td>
                <td>{{ s.total_signals }}</td>
                <td class="text-green">{{ s.approved }}</td>
                <td class="text-red">{{ s.denied }}</td>
                <td class="text-yellow">{{ s.reduced }}</td>
                <td>{{ s.approval_rate }}%</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <!-- Signal Traces Table -->
      <div class="card">
        <div class="card-title">SIGNAL TRACES ({{ store.decisionTotal }})</div>
        <div v-if="store.decisionTraces.length === 0" class="empty">No signal traces found</div>
        <div class="table-wrap" v-else>
          <table>
            <thead>
              <tr><th>Time</th><th>Symbol</th><th>Strategy</th><th>Direction</th><th>Decision</th><th>Reject Reason</th><th>Triggered Rules</th><th>Actions</th></tr>
            </thead>
            <tbody>
              <tr v-for="t in store.decisionTraces" :key="t.trace_id" :class="{ 'row-highlight': t.decision === 'DENIED' }">
                <td>{{ fmtTime(t.timestamp_ms) }}</td>
                <td>{{ t.symbol }}</td>
                <td>{{ t.strategy_name }}</td>
                <td><span class="badge" :class="t.direction === 'LONG' ? 'long' : 'short'">{{ t.direction }}</span></td>
                <td>
                  <span v-if="t.decision" class="badge" :class="t.decision === 'APPROVED' ? 'pass' : (t.decision === 'DENIED' ? 'fail' : 'warn')">{{ t.decision }}</span>
                  <span v-else class="text-muted">-</span>
                </td>
                <td>
                  <span v-if="t.reject_reason" class="text-red text-sm" :title="t.reject_reason">{{ t.reject_reason.length > 30 ? t.reject_reason.substring(0, 30) + '...' : t.reject_reason }}</span>
                  <span v-else-if="t.decision === 'APPROVED'" class="text-green text-sm">Risk check passed</span>
                  <span v-else class="text-muted">-</span>
                </td>
                <td>
                  <div v-if="t.triggered_rules && t.triggered_rules.length > 0" class="rule-tags">
                    <span v-for="rule in t.triggered_rules" :key="rule" class="rule-tag" :class="t.decision === 'DENIED' ? 'tag-fail' : 'tag-warn'">{{ rule }}</span>
                  </div>
                  <span v-else class="text-muted">-</span>
                </td>
                <td>
                  <button class="btn btn-sm btn-ghost" @click="showTraceDetail(t)">Details</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <!-- Trace Detail Modal -->
      <div v-if="selectedTrace" class="modal-overlay" @click="selectedTrace = null">
        <div class="modal-content" @click.stop>
          <div class="modal-header">
            <h3>Decision Detail - {{ selectedTrace.trace_id }}</h3>
            <button class="btn btn-ghost" @click="selectedTrace = null">×</button>
          </div>
          <div class="modal-body">
            <div class="detail-section">
              <h4>Signal Info</h4>
              <p><strong>Symbol:</strong> {{ selectedTrace.symbol }} | <strong>Direction:</strong> {{ selectedTrace.direction }}</p>
              <p><strong>Strategy:</strong> {{ selectedTrace.strategy_name }} | <strong>Source:</strong> {{ selectedTrace.source }}</p>
              <p><strong>Time:</strong> {{ fmtTime(selectedTrace.timestamp_ms) }}</p>
            </div>
            <div class="detail-section">
              <h4>Risk Decision</h4>
              <p><strong>Decision:</strong> <span class="badge" :class="selectedTrace.decision === 'APPROVED' ? 'pass' : (selectedTrace.decision === 'DENIED' ? 'fail' : 'warn')">{{ selectedTrace.decision }}</span></p>
              <p v-if="selectedTrace.reject_reason"><strong>Reason:</strong> <span class="text-red">{{ selectedTrace.reject_reason }}</span></p>
              <p v-if="selectedTrace.triggered_rules && selectedTrace.triggered_rules.length > 0"><strong>Triggered Rules:</strong> {{ selectedTrace.triggered_rules.join(', ') }}</p>
            </div>
            <div v-if="selectedTrace.suggestions && selectedTrace.suggestions.length > 0" class="detail-section">
              <h4>Suggestions</h4>
              <ul>
                <li v-for="(s, idx) in selectedTrace.suggestions" :key="idx">{{ s }}</li>
              </ul>
            </div>
          </div>
        </div>
      </div>
    </div>
  `,
});

// ── Strategies Page ───────────────────────────────────────────────────────────

const StrategiesPage = defineComponent({
  name: 'StrategiesPage',
  setup() {
    const loading = ref(false);

    async function loadStrategies() {
      loading.value = true;
      try {
        store.strategies = await get('/strategies/' + store.currentExchange + '?mode=' + store.currentMode);
      } catch (e) {
        addLog('WARN', 'Strategies load failed: ' + e.message);
        store.strategies = [];
      } finally {
        loading.value = false;
      }
    }

    async function toggleStrategy(s) {
      const action = s.enabled ? 'pause' : 'resume';
      const sid = s.strategy_id || s.name;
      try {
        await post('/strategies/' + store.currentExchange + '/' + sid + '/' + action + '?mode=' + store.currentMode);
        addLog('INFO', 'Strategy ' + sid + ' ' + action + 'd');
        await loadStrategies();
      } catch (e) {
        addLog('ERROR', 'Strategy ' + action + ' failed: ' + e.message);
      }
    }

    onMounted(() => loadStrategies());

    return { store, loading, loadStrategies, toggleStrategy };
  },
  template: `
    <div>
      <div class="page-header">
        <div class="page-title">策略管理</div>
        <div class="page-sub">StrategyLab</div>
        <div style="margin-left:auto">
          <button class="btn btn-ghost btn-sm" @click="loadStrategies"><span v-if="loading" class="spinner"></span> Refresh</button>
        </div>
      </div>

      <div class="card">
        <div class="card-title">REGISTERED STRATEGIES</div>
        <div v-if="store.strategies.length === 0" class="empty">No strategies registered on this node</div>
        <div class="table-wrap" v-else>
          <table>
            <thead><tr><th>Name</th><th>Instruments</th><th>Status</th><th>Actions</th></tr></thead>
            <tbody>
              <tr v-for="s in store.strategies" :key="s.strategy_id || s.name">
                <td>{{ s.strategy_id || s.name }}</td>
                <td style="color:var(--text-secondary)">{{ (s.instruments || []).join(', ') || '-' }}</td>
                <td>
                  <span class="badge" :class="s.enabled !== false ? 'running' : 'stopped'">{{ s.enabled !== false ? 'ACTIVE' : 'PAUSED' }}</span>
                </td>
                <td>
                  <button class="btn btn-sm" :class="s.enabled !== false ? 'btn-warn' : 'btn-primary'" @click="toggleStrategy(s)">
                    {{ s.enabled !== false ? 'Pause' : 'Resume' }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  `,
});

// ── Alerts Page ───────────────────────────────────────────────────────────────

const AlertsPage = defineComponent({
  name: 'AlertsPage',
  setup() {
    const loading = ref(false);
    const filter = reactive({ severity: '', status: '' });

    async function loadAlerts() {
      loading.value = true;
      try {
        let qs = '?limit=200';
        if (filter.severity) qs += '&severity=' + filter.severity;
        if (filter.status) qs += '&status=' + filter.status;
        const res = await get('/alerts' + qs);
        store.alerts = res.items || res || [];
        store.alertsTotal = res.total || store.alerts.length;
      } catch (e) {
        addLog('ERROR', 'Alerts load failed: ' + e.message);
      } finally {
        loading.value = false;
      }
    }

    async function ackAlert(alertId) {
      try {
        await post('/alerts/' + alertId + '/ack');
        const a = store.alerts.find(x => x.alert_id === alertId);
        if (a) a.status = 'acknowledged';
      } catch (e) {
        addLog('ERROR', 'Ack failed: ' + e.message);
      }
    }

    async function dismissAlert(alertId) {
      try {
        await post('/alerts/' + alertId + '/dismiss');
        const a = store.alerts.find(x => x.alert_id === alertId);
        if (a) a.status = 'dismissed';
      } catch (e) {
        addLog('ERROR', 'Dismiss failed: ' + e.message);
      }
    }

    onMounted(() => loadAlerts());

    return { store, loading, filter, loadAlerts, ackAlert, dismissAlert, fmtTS, sevClass };
  },
  template: `
    <div>
      <div class="page-header">
        <div class="page-title">告警中心</div>
        <div class="page-sub">Alerts ({{ store.alertsTotal }})</div>
        <div style="margin-left:auto">
          <button class="btn btn-ghost btn-sm" @click="loadAlerts"><span v-if="loading" class="spinner"></span> Refresh</button>
        </div>
      </div>

      <!-- Filters -->
      <div class="card" style="margin-bottom:16px">
        <div class="form-row cols-3">
          <div class="form-group">
            <label class="form-label">Severity</label>
            <select v-model="filter.severity" @change="loadAlerts">
              <option value="">All</option>
              <option value="critical">Critical</option>
              <option value="error">Error</option>
              <option value="warning">Warning</option>
            </select>
          </div>
          <div class="form-group">
            <label class="form-label">Status</label>
            <select v-model="filter.status" @change="loadAlerts">
              <option value="">All</option>
              <option value="active">Active</option>
              <option value="acknowledged">Acknowledged</option>
              <option value="dismissed">Dismissed</option>
            </select>
          </div>
        </div>
      </div>

      <div class="card">
        <div v-if="store.alerts.length === 0" class="empty">No alerts</div>
        <div class="table-wrap" v-else>
          <table>
            <thead><tr><th>Time</th><th>Severity</th><th>Type</th><th>Message</th><th>Status</th><th>Actions</th></tr></thead>
            <tbody>
              <tr v-for="a in store.alerts" :key="a.alert_id">
                <td>{{ fmtTS(a.timestamp_ms) }}</td>
                <td><span class="badge" :class="sevClass(a.severity)">{{ a.severity }}</span></td>
                <td style="color:var(--text-secondary)">{{ a.alert_type || a.type }}</td>
                <td>{{ a.message }}</td>
                <td><span class="badge" :class="a.status === 'active' ? 'warn' : 'pass'">{{ a.status }}</span></td>
                <td class="btn-group">
                  <button v-if="a.status === 'active'" class="btn btn-ghost btn-sm" @click="ackAlert(a.alert_id)">Ack</button>
                  <button v-if="a.status !== 'dismissed'" class="btn btn-ghost btn-sm" @click="dismissAlert(a.alert_id)">Dismiss</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  `,
});

// ── Market Page ───────────────────────────────────────────────────────────────

const MarketPage = defineComponent({
  name: 'MarketPage',
  setup() {
    const loading = ref(false);
    const selectedSymbol = ref('');
    const interval = ref('1m');
    const viewMode = ref('chart');
    const candleChartRef = ref(null);
    let chartInstance = null;

    async function loadSymbols() {
      try {
        store.marketSymbols = await get('/market/' + store.currentExchange + '/symbols?mode=' + store.currentMode);
        if (store.marketSymbols.length > 0 && !selectedSymbol.value) {
          selectedSymbol.value = store.marketSymbols[0];
        }
      } catch { store.marketSymbols = []; }
    }

    async function loadCandles() {
      if (!selectedSymbol.value) return;
      loading.value = true;
      try {
        store.marketCandles = await get('/market/' + store.currentExchange + '/candles?symbol=' + selectedSymbol.value + '&interval=' + interval.value + '&mode=' + store.currentMode);
        if (viewMode.value === 'chart') {
          nextTick(() => renderChart());
        }
      } catch { store.marketCandles = []; }
      finally { loading.value = false; }
    }

    function renderChart() {
      if (chartInstance) { chartInstance.dispose(); chartInstance = null; }
      if (candleChartRef.value && store.marketCandles.length > 0) {
        chartInstance = makeCandleChart(candleChartRef.value, store.marketCandles);
      }
    }

    onMounted(async () => {
      await loadSymbols();
      if (selectedSymbol.value) await loadCandles();
    });

    onUnmounted(() => {
      if (chartInstance) { chartInstance.dispose(); chartInstance = null; }
    });

    watch(selectedSymbol, () => { if (selectedSymbol.value) loadCandles(); });
    watch(interval, () => { if (selectedSymbol.value) loadCandles(); });
    watch(viewMode, (v) => {
      if (v === 'chart') nextTick(() => renderChart());
    });

    return { store, loading, selectedSymbol, interval, viewMode, candleChartRef, loadCandles, fmtPrice, fmtTS };
  },
  template: `
    <div>
      <div class="page-header">
        <div class="page-title">实时行情</div>
        <div class="page-sub">MarketView</div>
      </div>

      <div class="card" style="margin-bottom:16px">
        <div class="form-row cols-4">
          <div class="form-group">
            <label class="form-label">Symbol</label>
            <select v-model="selectedSymbol">
              <option v-for="s in store.marketSymbols" :key="s" :value="s">{{ s }}</option>
            </select>
          </div>
          <div class="form-group">
            <label class="form-label">Interval</label>
            <select v-model="interval">
              <option value="1m">1m</option>
              <option value="5m">5m</option>
              <option value="15m">15m</option>
              <option value="1h">1h</option>
              <option value="4h">4h</option>
              <option value="1d">1d</option>
            </select>
          </div>
          <div class="form-group">
            <label class="form-label">View</label>
            <select v-model="viewMode">
              <option value="chart">Chart</option>
              <option value="table">Table</option>
            </select>
          </div>
          <div class="form-group" style="justify-content:flex-end">
            <button class="btn btn-primary btn-sm" @click="loadCandles" style="margin-top:auto">
              <span v-if="loading" class="spinner"></span> Refresh
            </button>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-title">{{ selectedSymbol }} ({{ interval }})</div>
        <div v-if="loading && store.marketCandles.length === 0" class="empty"><span class="spinner"></span> Loading...</div>
        <div v-else-if="store.marketCandles.length === 0" class="empty">No candle data</div>
        <template v-else>
          <div v-show="viewMode === 'chart'" ref="candleChartRef" style="width:100%;height:480px"></div>
          <div v-if="viewMode === 'table'" class="table-wrap" style="max-height:500px;overflow-y:auto">
            <table>
              <thead><tr><th>Time</th><th>Open</th><th>High</th><th>Low</th><th>Close</th><th>Volume</th></tr></thead>
              <tbody>
                <tr v-for="(c, i) in store.marketCandles.slice().reverse().slice(0, 200)" :key="i">
                  <td>{{ fmtTS(c.ts_open) }}</td>
                  <td>{{ fmtPrice(c.open) }}</td>
                  <td class="text-green">{{ fmtPrice(c.high) }}</td>
                  <td class="text-red">{{ fmtPrice(c.low) }}</td>
                  <td>{{ fmtPrice(c.close) }}</td>
                  <td style="color:var(--text-secondary)">{{ fmtPrice(c.volume, 0) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </template>
      </div>
    </div>
  `,
});

// ── Audit Page ────────────────────────────────────────────────────────────────

const AuditPage = defineComponent({
  name: 'AuditPage',
  setup() {
    const loading = ref(false);

    async function loadAudit() {
      loading.value = true;
      try {
        const res = await get('/audit?limit=200');
        store.auditEntries = res.items || res || [];
      } catch { store.auditEntries = []; }
      finally { loading.value = false; }
    }

    onMounted(() => loadAudit());

    return { store, loading, loadAudit, fmtTS };
  },
  template: `
    <div>
      <div class="page-header">
        <div class="page-title">审计日志</div>
        <div class="page-sub">AuditView</div>
        <div style="margin-left:auto">
          <button class="btn btn-ghost btn-sm" @click="loadAudit"><span v-if="loading" class="spinner"></span> Refresh</button>
        </div>
      </div>

      <div class="card">
        <div v-if="store.auditEntries.length === 0" class="empty">No audit entries</div>
        <div class="table-wrap" v-else>
          <table>
            <thead><tr><th>Time</th><th>Node</th><th>Action</th><th>Actor</th><th>Result</th><th>Reason</th></tr></thead>
            <tbody>
              <tr v-for="(e, i) in store.auditEntries" :key="i">
                <td>{{ fmtTS(e.ts) }}</td>
                <td>{{ e.node_id || '-' }}</td>
                <td>{{ e.action }}</td>
                <td style="color:var(--text-secondary)">{{ e.actor }}</td>
                <td><span class="badge" :class="e.result === 'success' ? 'pass' : 'fail'">{{ e.result }}</span></td>
                <td style="color:var(--text-muted);max-width:300px;overflow:hidden;text-overflow:ellipsis">{{ e.reason || '-' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  `,
});

// ── Backtest Page ─────────────────────────────────────────────────────────────

const BacktestPage = defineComponent({
  name: 'BacktestPage',
  setup() {
    const btEquityRef = ref(null);
    const btDdRef = ref(null);

    async function runBacktest() {
      store.btRunning = true;
      store.btResult = null;
      store.btError = null;
      try {
        store.btResult = await post('/backtest', store.bt);
        nextTick(() => {
          if (store.btResult && store.btResult.equity_curve) {
            makeEquityChart(btEquityRef.value, store.btResult.equity_curve);
            makeDrawdownChart(btDdRef.value, store.btResult.equity_curve);
          }
        });
      } catch (e) {
        store.btError = e.message;
      } finally {
        store.btRunning = false;
      }
    }

    onMounted(() => {
      if (store.btResult && store.btResult.equity_curve) {
        nextTick(() => {
          makeEquityChart(btEquityRef.value, store.btResult.equity_curve);
          makeDrawdownChart(btDdRef.value, store.btResult.equity_curve);
        });
      }
    });

    return { store, btEquityRef, btDdRef, runBacktest, fmtPct };
  },
  template: `
    <div>
      <div class="page-header">
        <div class="page-title">回测</div>
        <div class="page-sub">BacktestView</div>
      </div>

      <!-- Config -->
      <div class="card" style="margin-bottom:16px">
        <div class="card-title">BACKTEST PARAMETERS</div>
        <div class="form-row cols-4">
          <div class="form-group">
            <label class="form-label">Strategy</label>
            <input v-model="store.bt.strategy" />
          </div>
          <div class="form-group">
            <label class="form-label">Instrument</label>
            <input v-model="store.bt.instrument_id" />
          </div>
          <div class="form-group">
            <label class="form-label">Interval</label>
            <select v-model="store.bt.interval">
              <option value="1m">1m</option>
              <option value="5m">5m</option>
              <option value="15m">15m</option>
              <option value="1h">1h</option>
            </select>
          </div>
          <div class="form-group">
            <label class="form-label">Leverage</label>
            <input type="number" v-model.number="store.bt.leverage" min="1" max="100" />
          </div>
        </div>
        <div class="form-row cols-4">
          <div class="form-group">
            <label class="form-label">Start Date</label>
            <input type="date" v-model="store.bt.start" />
          </div>
          <div class="form-group">
            <label class="form-label">End Date</label>
            <input type="date" v-model="store.bt.end" />
          </div>
          <div class="form-group">
            <label class="form-label">Initial Balance</label>
            <input type="number" v-model.number="store.bt.balance" />
          </div>
          <div class="form-group" style="justify-content:flex-end">
            <button class="btn btn-primary" @click="runBacktest" :disabled="store.btRunning" style="margin-top:auto">
              <span v-if="store.btRunning" class="spinner"></span> Run Backtest
            </button>
          </div>
        </div>
      </div>

      <!-- Error -->
      <div v-if="store.btError" class="card" style="margin-bottom:16px;border-color:var(--red)">
        <div style="color:var(--red)">Error: {{ store.btError }}</div>
      </div>

      <!-- Results -->
      <div v-if="store.btResult">
        <div class="backtest-metric-row">
          <div class="bm-card"><div class="bm-label">TOTAL RETURN</div><div class="bm-value" :class="store.btResult.total_return_pct >= 0 ? 'text-green' : 'text-red'">{{ fmtPct(store.btResult.total_return_pct) }}</div></div>
          <div class="bm-card"><div class="bm-label">MAX DRAWDOWN</div><div class="bm-value text-red">{{ fmtPct(-Math.abs(store.btResult.max_drawdown_pct)) }}</div></div>
          <div class="bm-card"><div class="bm-label">WIN RATE</div><div class="bm-value">{{ store.btResult.win_rate_pct.toFixed(1) }}%</div></div>
          <div class="bm-card"><div class="bm-label">TRADES</div><div class="bm-value">{{ store.btResult.num_trades }}</div></div>
          <div class="bm-card"><div class="bm-label">SHARPE</div><div class="bm-value">{{ store.btResult.sharpe_ratio != null ? store.btResult.sharpe_ratio.toFixed(2) : '-' }}</div></div>
          <div class="bm-card"><div class="bm-label">REJECTION RATE</div><div class="bm-value">{{ store.btResult.signal_rejection_rate_pct.toFixed(1) }}%</div></div>
        </div>

        <div class="grid-2">
          <div class="card">
            <div class="card-title">EQUITY CURVE</div>
            <div ref="btEquityRef" class="chart-box"></div>
          </div>
          <div class="card">
            <div class="card-title">DRAWDOWN</div>
            <div ref="btDdRef" class="chart-box"></div>
          </div>
        </div>
      </div>
    </div>
  `,
});

// ── Settings Page ─────────────────────────────────────────────────────────────

const SettingsPage = defineComponent({
  name: 'SettingsPage',
  setup() {
    const loading = ref(false);

    const configLabels = {
      max_daily_loss_pct: '日最大亏损 % (R1)',
      single_risk_pct: '单笔最大风险 % (R2)',
      max_symbol_position_pct: '单品种最大仓位 % (R3)',
      symbol_daily_loss_pct: '单品种日亏损 % (R4)',
      max_margin_utilization: '保证金利用率上限 % (R5)',
      same_dir_exposure_pct: '同向暴露上限 % (R6)',
    };

    const configRanges = {
      max_daily_loss_pct: [0.1, 50],
      single_risk_pct: [0.1, 20],
      max_symbol_position_pct: [1, 100],
      symbol_daily_loss_pct: [0.1, 20],
      max_margin_utilization: [10, 100],
      same_dir_exposure_pct: [1, 100],
    };

    async function loadConfig() {
      loading.value = true;
      try {
        const data = await get('/config/' + store.currentExchange + '?mode=' + store.currentMode);
        store.runtimeConfig = data;
        store.configEdits = { ...data.params };
      } catch (e) {
        addLog('WARN', 'Config load failed: ' + e.message);
      } finally {
        loading.value = false;
      }
    }

    async function saveConfig() {
      store.configSaving = true;
      try {
        const params = {};
        for (const [k, v] of Object.entries(store.configEdits)) {
          params[k] = parseFloat(v);
        }
        const data = await put('/config/' + store.currentExchange + '?mode=' + store.currentMode, { params });
        store.runtimeConfig = data;
        store.configEdits = { ...data.params };
        addLog('INFO', 'Risk config updated');
      } catch (e) {
        addLog('ERROR', 'Config save failed: ' + e.message);
      } finally {
        store.configSaving = false;
      }
    }

    async function resetConfig() {
      store.confirm = {
        show: true,
        title: 'Reset Config',
        msg: 'Reset all risk parameters to defaults?',
        ok: async () => {
          store.confirm.show = false;
          try {
            const data = await del('/config/' + store.currentExchange + '/reset?mode=' + store.currentMode);
            store.runtimeConfig = data;
            store.configEdits = { ...data.params };
            addLog('INFO', 'Config reset to defaults');
          } catch (e) {
            addLog('ERROR', 'Config reset failed: ' + e.message);
          }
        },
      };
    }

    onMounted(() => loadConfig());

    return { store, loading, configLabels, configRanges, loadConfig, saveConfig, resetConfig };
  },
  template: `
    <div>
      <div class="page-header">
        <div class="page-title">配置管理</div>
        <div class="page-sub">Settings</div>
      </div>

      <!-- Node Selector -->
      <div class="card" style="margin-bottom:16px">
        <div class="card-title">NODE CONTEXT</div>
        <div class="form-row cols-2">
          <div class="form-group">
            <label class="form-label">Exchange</label>
            <select v-model="store.currentExchange" @change="loadConfig">
              <option v-for="n in store.nodes" :key="n.exchange" :value="n.exchange">{{ n.exchange }} ({{ n.mode }})</option>
              <option v-if="store.nodes.length === 0" value="binance">binance</option>
            </select>
          </div>
          <div class="form-group">
            <label class="form-label">Mode</label>
            <select v-model="store.currentMode" @change="loadConfig">
              <option value="live">Live</option>
              <option value="paper">Paper</option>
            </select>
          </div>
        </div>
      </div>

      <!-- Risk Config Editor -->
      <div class="card">
        <div class="card-title" style="display:flex;align-items:center;justify-content:space-between">
          RUNTIME RISK PARAMETERS
          <div class="btn-group">
            <button class="btn btn-ghost btn-sm" @click="resetConfig">Reset</button>
            <button class="btn btn-primary btn-sm" @click="saveConfig" :disabled="store.configSaving">
              <span v-if="store.configSaving" class="spinner"></span> Save
            </button>
          </div>
        </div>

        <div v-if="!store.runtimeConfig && !loading" class="empty">Config not available. Node may not be running.</div>
        <div v-if="store.runtimeConfig" style="display:grid;gap:12px">
          <div v-for="(val, key) in store.configEdits" :key="key" class="form-row cols-2" style="margin-bottom:0">
            <div class="form-group">
              <label class="form-label">{{ configLabels[key] || key }}</label>
            </div>
            <div class="form-group">
              <input type="number" v-model.number="store.configEdits[key]"
                :min="configRanges[key] ? configRanges[key][0] : 0"
                :max="configRanges[key] ? configRanges[key][1] : 100"
                step="0.1" />
            </div>
          </div>
        </div>
      </div>

      <!-- Auth Section -->
      <div class="card" style="margin-top:16px">
        <div class="card-title">AUTHENTICATION</div>
        <div style="display:flex;align-items:center;gap:12px">
          <span style="color:var(--text-secondary)">Logged in with API Key</span>
          <button class="btn btn-danger btn-sm" @click="doLogout">Logout</button>
        </div>
      </div>
    </div>
  `,
});

// ═══════════════════════════════════════════════════════════════════════════════
// 8. Logging helper
// ═══════════════════════════════════════════════════════════════════════════════

function addLog(level, msg) {
  const now = new Date().toLocaleTimeString('en-US', { hour12: false });
  store.logs.unshift({ ts: now, level, msg });
  if (store.logs.length > 200) store.logs.pop();
}

// ═══════════════════════════════════════════════════════════════════════════════
// 9. Logout (global)
// ═══════════════════════════════════════════════════════════════════════════════

function doLogout() {
  localStorage.removeItem('ztrade_api_key');
  store.authenticated = false;
  store.loginKey = '';
  store.loginError = '';
  wsManager.disconnect();
}

// ═══════════════════════════════════════════════════════════════════════════════
// 10. Main App
// ═══════════════════════════════════════════════════════════════════════════════

const app = createApp({
  components: {
    DashboardPage,
    PositionsPage,
    RiskPage,
    DecisionsPage,
    StrategiesPage,
    AlertsPage,
    MarketPage,
    AuditPage,
    BacktestPage,
    SettingsPage,
  },

  setup() {
    // ── Hash-based router ────────────────────────────────────
    function hashNav() {
      const h = location.hash.slice(2) || 'dashboard';
      store.page = h;
    }
    window.addEventListener('hashchange', hashNav);
    hashNav();

    function nav(page) {
      location.hash = '#/' + page;
    }

    // ── Computed ─────────────────────────────────────────────
    const primaryNode = computed(() =>
      store.nodes.find(n => n.state === 'RUNNING') || store.nodes[0] || null
    );

    const activeAlertCount = computed(() =>
      store.alerts.filter(a => a.status === 'active').length
    );

    const pageTitle = computed(() => {
      const titles = {
        dashboard: '运维监控', positions: '仓位管理', risk: '风险大脑',
        decisions: '决策实验室', strategies: '策略管理', alerts: '告警中心',
        market: '实时行情', audit: '审计日志', backtest: '回测', settings: '配置管理',
      };
      return titles[store.page] || store.page;
    });

    // ── Data fetching ────────────────────────────────────────
    async function fetchAll() {
      await Promise.allSettled([
        fetchNodes(),
        fetchPositions(),
        fetchOrders(),
      ]);
    }

    async function fetchNodes() {
      try {
        store.nodes = await get('/nodes');
        // Auto-set exchange from first node
        if (store.nodes.length > 0 && !store.nodes.find(n => n.exchange === store.currentExchange)) {
          store.currentExchange = store.nodes[0].exchange;
          store.currentMode = store.nodes[0].mode || 'live';
        }
      } catch { addLog('ERROR', 'Failed to fetch nodes'); }
    }

    async function fetchPositions() {
      try { store.positions = await get('/positions'); } catch { /* silent */ }
    }

    async function fetchOrders() {
      try {
        const data = await get('/orders?limit=50');
        store.orders = Array.isArray(data) ? data.slice(0, 50) : [];
      } catch { /* silent */ }
    }

    // ── Auth ─────────────────────────────────────────────────
    async function doLogin() {
      if (!store.loginKey.trim()) {
        store.loginError = 'Please enter API Key';
        return;
      }
      localStorage.setItem('ztrade_api_key', store.loginKey.trim());
      try {
        await api('GET', '/nodes');
        store.authenticated = true;
        store.loginError = '';
        await fetchAll();
        startWS();
        store._pollTimer = setInterval(() => fetchAll(), 10000);
      } catch (e) {
        localStorage.removeItem('ztrade_api_key');
        store.loginError = e.message.includes('Unauthorized') ? 'API Key incorrect' : 'Connection failed: ' + e.message;
      }
    }

    // ── WebSocket ────────────────────────────────────────────
    function startWS() {
      wsManager.onSnapshot((msg) => {
        store.wsSnapshot = msg;
        const d = msg.data;
        if (d.nodes) store.nodes = d.nodes;
        if (d.positions) store.positions = d.positions;
        if (d.portfolio) Object.assign(store.portfolio, d.portfolio);
      });

      wsManager.onEvent((msg) => {
        const data = msg.data;

        // Handle decision events
        if (msg.event_type === 'signal_new') {
          // New signal generated
          const signal = {
            trace_id: data.trace_id,
            timestamp_ms: data.ts_event,
            symbol: data.instrument_id,
            strategy_name: data.strategy_id,
            direction: data.direction,
            source: 'INTERNAL',
            decision: null,
            intent_status: null,
            _isNew: true,  // Mark as new for animation
          };
          store.decisionTraces.unshift(signal);
          store.wsDecisionEvents.unshift({ type: 'signal', ts: Date.now(), data: signal });
          addLog('INFO', `[SIGNAL] ${data.direction} ${data.instrument_id} from ${data.strategy_id}`);
        }
        else if (msg.event_type === 'risk_check') {
          // Risk check completed
          const trace = store.decisionTraces.find(t => t.trace_id === data.trace_id);
          if (trace) {
            trace.decision = data.decision;
            trace.reject_reason = data.reason;
            trace.triggered_rules = data.triggered_rules || [];
          }
          store.wsDecisionEvents.unshift({ type: 'risk', ts: Date.now(), data: data });
          const status = data.decision === 'APPROVED' ? 'PASS' : (data.decision === 'DENIED' ? 'FAIL' : 'WARN');
          addLog('INFO', `[RISK] ${data.decision} - ${data.reason || 'Risk check completed'}`);
        }
        else if (msg.event_type === 'intent_update') {
          // Order intent status changed
          const trace = store.decisionTraces.find(t => t.trace_id === data.signal_id);
          if (trace) {
            trace.intent_status = data.status;
          }
          store.wsDecisionEvents.unshift({ type: 'intent', ts: Date.now(), data: data });
        }
        else if (msg.event_type === 'order_filled') {
          fetchOrders();
          addLog('INFO', `[FILLED] ${data.instrument_id} ${data.side} ${data.filled_qty}`);
        }
        else if (msg.event_type === 'order_rejected') {
          addLog('ERROR', `[ORDER REJECTED] ${data.instrument_id}: ${data.reason}`);
        }
        else if (msg.event_type === 'alert') {
          // Add to alerts list
          if (data && data.alert_id) {
            const exists = store.alerts.find(a => a.alert_id === data.alert_id);
            if (!exists) store.alerts.unshift(data);
          }
          addLog('WARN', `[ALERT] ${data.message || data.alert_type}`);
        }
        else {
          // Unknown event type - log for debugging
          addLog('DEBUG', `[${msg.event_type}] ${JSON.stringify(data).slice(0, 80)}`);
        }

        // Keep only last 100 events
        if (store.wsDecisionEvents.length > 100) {
          store.wsDecisionEvents = store.wsDecisionEvents.slice(0, 100);
        }
      });

      wsManager.connect();
    }

    // ── Commands ─────────────────────────────────────────────
    function askCommand(exchange, type) {
      const labels = { SHUTDOWN: 'Shutdown', RESTART: 'Restart', PAUSE: 'Pause', RESUME: 'Resume' };
      store.confirm = {
        show: true,
        title: (labels[type] || type) + ' - ' + exchange,
        msg: 'Send ' + type + ' command to node "' + exchange + '"?',
        ok: () => sendCommand(exchange, type),
      };
    }

    async function sendCommand(exchange, type) {
      store.confirm.show = false;
      const key = exchange + '_' + type;
      store.cmdLoading[key] = true;
      try {
        const res = await post('/nodes/' + exchange + '/command', { type });
        addLog('INFO', exchange + ': ' + type + ' -> ' + (res.message || 'OK'));
        setTimeout(() => fetchNodes(), 1000);
      } catch (e) {
        addLog('ERROR', exchange + ': ' + type + ' failed - ' + e.message);
      } finally {
        store.cmdLoading[key] = false;
      }
    }

    // Close position command
    function closePosition(pos) {
      store.confirm = {
        show: true,
        title: 'Close Position',
        msg: 'Close ' + pos.side + ' ' + pos.quantity + ' ' + pos.instrument_id + '?',
        ok: async () => {
          store.confirm.show = false;
          try {
            await post('/nodes/' + store.currentExchange + '/command', {
              type: 'CLOSE_POSITION',
              payload: { instrument_id: pos.instrument_id, strategy_id: pos.strategy_id },
            });
            addLog('INFO', 'Close position command sent for ' + pos.instrument_id);
          } catch (e) {
            addLog('ERROR', 'Close position failed: ' + e.message);
          }
        },
      };
    }

    // ── Lifecycle ────────────────────────────────────────────
    onMounted(async () => {
      if (!store.authenticated) return;
      await fetchAll();
      startWS();
      store._pollTimer = setInterval(() => fetchAll(), 10000);
    });

    onUnmounted(() => {
      clearInterval(store._pollTimer);
      wsManager.disconnect();
    });

    return {
      store,
      nav,
      doLogin,
      doLogout,
      askCommand,
      closePosition,
      primaryNode,
      activeAlertCount,
      pageTitle,
      fmtUSD, fmtPct, fmtTS,
      stateClass,
      NAV_ITEMS,
    };
  },

  template: `
    <!-- Login Screen -->
    <div v-if="!store.authenticated" class="login-screen">
      <div class="login-box">
        <div class="login-logo" style="margin-bottom:24px">
          <div class="logo-mark" style="width:48px;height:48px;font-size:24px;margin:0 auto 12px">Z</div>
          <div class="logo-text" style="font-size:20px">Z-<span>Trade</span></div>
          <div style="color:var(--text-muted);font-size:12px;margin-top:6px">Trading Management System</div>
        </div>
        <div class="form-group" style="margin-bottom:16px">
          <label class="form-label">API KEY</label>
          <input type="password" v-model="store.loginKey" placeholder="Enter your API key..." @keyup.enter="doLogin" style="width:100%" />
        </div>
        <div v-if="store.loginError" style="color:var(--red);font-size:12px;margin-bottom:12px">{{ store.loginError }}</div>
        <button class="btn btn-primary" @click="doLogin" style="width:100%">Connect</button>
      </div>
    </div>

    <!-- Main Layout -->
    <div v-else class="layout">
      <!-- Sidebar -->
      <div class="sidebar">
        <div class="sidebar-logo">
          <div class="logo-mark">Z</div>
          <div class="logo-text">Z-<span>Trade</span></div>
        </div>
        <div class="sidebar-nav">
          <template v-for="item in NAV_ITEMS" :key="item.key || item.section">
            <div v-if="item.section" class="nav-section">{{ item.section }}</div>
            <div v-else class="nav-item" :class="{ active: store.page === item.key }" @click="nav(item.key)">
              <span class="nav-icon" v-html="item.icon"></span>
              <span class="nav-label">{{ item.label }}</span>
              <span v-if="item.key === 'alerts' && activeAlertCount > 0" class="nav-badge">{{ activeAlertCount }}</span>
            </div>
          </template>
        </div>
        <div class="sidebar-footer">
          <div style="display:flex;align-items:center;gap:6px">
            <span class="dot ws" :class="{ off: !store.wsConnected }"></span>
            {{ store.wsConnected ? 'Live' : 'Offline' }}
          </div>
        </div>
      </div>

      <!-- Main Content -->
      <div class="main">
        <!-- Top Bar -->
        <div class="topbar">
          <div class="topbar-title">{{ pageTitle }}</div>
          <div class="topbar-spacer"></div>

          <!-- Node Selector -->
          <select v-if="store.nodes.length > 0" style="font-size:11px;padding:4px 8px;background:var(--bg-card);border-color:var(--border);color:var(--text-secondary);border-radius:4px"
            :value="store.currentExchange"
            @change="store.currentExchange = $event.target.value; localStorage.setItem('ztrade_exchange', $event.target.value)">
            <option v-for="n in store.nodes" :key="n.node_id" :value="n.exchange">{{ n.exchange }} ({{ n.mode }})</option>
          </select>

          <!-- Node Chip -->
          <div class="node-chip" v-if="primaryNode">
            <span class="dot" :class="stateClass(primaryNode.state)"></span>
            <span>{{ primaryNode.exchange }}</span>
            <span style="color:var(--text-muted)">{{ primaryNode.mode }}</span>
          </div>

          <!-- WS Status -->
          <div class="ws-status">
            <span class="dot ws" :class="{ off: !store.wsConnected }"></span>
            {{ store.wsConnected ? 'WS' : 'WS Off' }}
          </div>
        </div>

        <!-- HALTED Banner -->
        <div v-if="primaryNode && primaryNode.risk_state === 'HALTED'" style="background:var(--red-dim);border-bottom:1px solid var(--red);padding:8px 20px;display:flex;align-items:center;gap:8px;font-size:12px">
          <span class="badge halted alert-blink">HALTED</span>
          <span style="color:var(--red)">Risk engine is HALTED. Trading is paused.</span>
          <span style="flex:1"></span>
          <button class="btn btn-warn btn-sm" @click="nav('risk')">View Risk</button>
        </div>

        <!-- Page Content -->
        <div class="content">
          <DashboardPage v-if="store.page === 'dashboard'" />
          <PositionsPage v-else-if="store.page === 'positions'" @close-position="closePosition" />
          <RiskPage v-else-if="store.page === 'risk'" />
          <DecisionsPage v-else-if="store.page === 'decisions'" />
          <StrategiesPage v-else-if="store.page === 'strategies'" />
          <AlertsPage v-else-if="store.page === 'alerts'" />
          <MarketPage v-else-if="store.page === 'market'" />
          <AuditPage v-else-if="store.page === 'audit'" />
          <BacktestPage v-else-if="store.page === 'backtest'" />
          <SettingsPage v-else-if="store.page === 'settings'" />
          <div v-else class="card" style="margin-top:32px;text-align:center;padding:48px">
            <div style="font-size:14px;color:var(--text-secondary);margin-bottom:8px">Page "{{ store.page }}" is not available</div>
            <button class="btn btn-ghost btn-sm" @click="nav('dashboard')">Back to Dashboard</button>
          </div>
        </div>
      </div>

      <!-- Confirm Dialog -->
      <div v-if="store.confirm.show" class="modal-overlay" @click.self="store.confirm.show = false">
        <div class="modal-box">
          <div class="modal-title">{{ store.confirm.title }}</div>
          <div class="modal-msg">{{ store.confirm.msg }}</div>
          <div class="modal-actions">
            <button class="btn btn-ghost" @click="store.confirm.show = false">Cancel</button>
            <button class="btn btn-danger" @click="store.confirm.ok && store.confirm.ok()">Confirm</button>
          </div>
        </div>
      </div>
    </div>
  `,
});

app.mount('#app');
