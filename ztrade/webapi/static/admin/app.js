/* Z-Trade Admin UI — Vue 3 Application */

const { createApp, ref, computed, watch, onMounted, onUnmounted, nextTick } = Vue;

// ── API helper ─────────────────────────────────────────────────────────────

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
    // Key invalid — clear stored key and reload to show login screen
    localStorage.removeItem('ztrade_api_key');
    window._ztrade_app && (window._ztrade_app.authenticated = false);
    throw new Error('Unauthorized — please reconnect');
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || res.statusText);
  }
  return res.json();
}

const get = (path) => api('GET', path);
const post = (path, body) => api('POST', path, body);

// ── ECharts helpers ────────────────────────────────────────────────────────

function makeEquityChart(el, curve) {
  if (!el || !window.echarts) return;
  const chart = echarts.init(el, 'dark');
  const times = curve.map(([ts]) => new Date(ts).toLocaleDateString());
  const values = curve.map(([, v]) => (+v).toFixed(2));
  chart.setOption({
    backgroundColor: 'transparent',
    grid: { left: 60, right: 20, top: 20, bottom: 30 },
    tooltip: { trigger: 'axis', formatter: p => `${p[0].name}<br/>$${(+p[0].value).toLocaleString()}` },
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
  if (!el || !window.echarts || curve.length < 2) return;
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
    tooltip: { trigger: 'axis', formatter: p => `${p[0].name}<br/>DD: ${p[0].value}%` },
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

// ── Utilities ──────────────────────────────────────────────────────────────

function fmtPct(v, decimals = 2) {
  if (v == null) return 'N/A';
  const n = +v;
  return (n >= 0 ? '+' : '') + n.toFixed(decimals) + '%';
}

function fmtUSD(v) {
  if (v == null) return '—';
  return '$' + (+v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function fmtTS(ms) {
  if (!ms) return '—';
  return new Date(ms).toLocaleTimeString();
}

function nodeStateClass(s) {
  return (s || '').toLowerCase();
}

function pnlClass(v) {
  return +v >= 0 ? 'text-green' : 'text-red';
}

// ── Main App ───────────────────────────────────────────────────────────────

createApp({
  // ── Data ────────────────────────────────────────────────────────────────
  data() {
    return {
      // Auth
      authenticated: !!localStorage.getItem('ztrade_api_key'),
      loginKey: '',
      loginError: '',

      page: 'dashboard',

      // Node data
      nodes: [],

      // Positions
      positions: [],

      // Orders
      orders: [],

      // Risk (per exchange)
      riskData: {},

      // Portfolio
      portfolio: { total_equity: 0, unrealized_pnl: 0, realized_pnl_today: 0, positions_count: 0, equity_curve: [] },

      // Backtest
      bt: { strategy: 'ma_cross', instrument_id: 'BTCUSDT', interval: '1m', start: '2024-01-01', end: '2024-06-01', balance: 10000, leverage: 10 },
      btResult: null,
      btRunning: false,
      btError: null,

      // Logs
      logs: [],

      // WebSocket
      ws: null,
      wsConnected: false,
      wsRetryDelay: 1000,

      // Confirm dialog
      confirm: { show: false, title: '', msg: '', ok: null },

      // Command loading state
      cmdLoading: {},

      // AI Console
      aiStatus: null,
      aiDecisions: [],
      aiAuditLog: [],

      // Runtime Config (Track A)
      runtimeConfig: null,
      configEdits: {},
      configSaving: false,

      // Trade Records (Track C)
      trades: [],
      tradesExpanded: {},

      // Polling
      _pollTimer: null,
    };
  },

  // ── Computed ─────────────────────────────────────────────────────────────
  computed: {
    primaryNode() {
      return this.nodes.find(n => n.state === 'RUNNING') || this.nodes[0] || null;
    },
    totalEquity() {
      return this.portfolio.total_equity || 0;
    },
    todayPnl() {
      return this.portfolio.realized_pnl_today || 0;
    },
    equityCurve() {
      return this.portfolio.equity_curve || [];
    },
    openPositionsCount() {
      return this.positions.length;
    },
    runningNodeCount() {
      return this.nodes.filter(n => n.state === 'RUNNING').length;
    },
  },

  // ── Lifecycle ─────────────────────────────────────────────────────────────
  async mounted() {
    window._ztrade_app = this;
    if (!this.authenticated) return;  // wait for login
    await this.fetchAll();
    this.connectWS();
    this._pollTimer = setInterval(() => this.fetchAll(), 10000);
  },

  beforeUnmount() {
    clearInterval(this._pollTimer);
    if (this.ws) this.ws.close();
  },

  // ── Methods ───────────────────────────────────────────────────────────────
  methods: {

    // ── Auth ─────────────────────────────────────────────────────────────────
    async doLogin() {
      if (!this.loginKey.trim()) {
        this.loginError = '请输入 API Key';
        return;
      }
      // If no ZTRADE_API_KEY is configured on server, any key passes.
      // Try a lightweight request to validate.
      localStorage.setItem('ztrade_api_key', this.loginKey.trim());
      try {
        await api('GET', '/nodes');
        this.authenticated = true;
        this.loginError = '';
        window._ztrade_app = this;
        await this.fetchAll();
        this.connectWS();
      } catch (e) {
        localStorage.removeItem('ztrade_api_key');
        this.loginError = e.message.includes('Unauthorized') ? 'API Key 错误' : ('连接失败: ' + e.message);
      }
    },

    doLogout() {
      localStorage.removeItem('ztrade_api_key');
      this.authenticated = false;
      this.loginKey = '';
      this.loginError = '';
      if (this.ws) { this.ws.close(); this.ws = null; }
    },

    // ── Navigation ──────────────────────────────────────────────────────────
    nav(p) {
      this.page = p;
      // Render charts after DOM update
      if (p === 'dashboard') nextTick(() => this.renderDashboardCharts());
      if (p === 'backtest' && this.btResult) nextTick(() => this.renderBtCharts());
      if (p === 'config') nextTick(() => this.loadConfig());
      if (p === 'trades') nextTick(() => this.loadTrades());
    },

    // ── Fetch ────────────────────────────────────────────────────────────────
    async fetchAll() {
      await Promise.allSettled([
        this.fetchNodes(),
        this.fetchPositions(),
        this.fetchOrders(),
      ]);
    },

    async fetchNodes() {
      try { this.nodes = await get('/nodes'); }
      catch { this.addLog('ERROR', 'Failed to fetch nodes'); }
    },

    async fetchPositions() {
      try { this.positions = await get('/positions'); }
      catch { /* silent */ }
    },

    async fetchOrders() {
      try { this.orders = (await get('/orders?limit=50')).slice(0, 50); }
      catch { /* silent */ }
    },

    async fetchRisk(exchange) {
      try {
        const r = await get(`/risk/${exchange}`);
        this.riskData = { ...this.riskData, [exchange]: r };
      } catch { /* node may not be in-process */ }
    },

    // ── Commands ─────────────────────────────────────────────────────────────
    askCommand(exchange, type) {
      const labels = { SHUTDOWN: '关闭', RESTART: '重启', PAUSE: '暂停', RESUME: '恢复' };
      const danger = ['SHUTDOWN', 'RESTART'];
      this.confirm = {
        show: true,
        title: `${labels[type] || type} — ${exchange}`,
        msg: `确认要对节点 "${exchange}" 发送 ${type} 命令吗？`,
        ok: () => this.sendCommand(exchange, type),
      };
    },

    async sendCommand(exchange, type) {
      this.confirm.show = false;
      const key = `${exchange}_${type}`;
      this.cmdLoading[key] = true;
      try {
        const res = await post(`/nodes/${exchange}/command`, { type });
        this.addLog('INFO', `${exchange}: ${type} → ${res.message}`);
        setTimeout(() => this.fetchNodes(), 1000);
      } catch (e) {
        this.addLog('ERROR', `${exchange}: ${type} failed — ${e.message}`);
      } finally {
        this.cmdLoading[key] = false;
      }
    },

    // ── Backtest ──────────────────────────────────────────────────────────────
    async runBacktest() {
      this.btRunning = true;
      this.btResult = null;
      this.btError = null;
      try {
        this.btResult = await post('/backtest', this.bt);
        nextTick(() => this.renderBtCharts());
      } catch (e) {
        this.btError = e.message;
      } finally {
        this.btRunning = false;
      }
    },

    // ── Charts ────────────────────────────────────────────────────────────────
    renderDashboardCharts() {
      makeEquityChart(this.$refs.dashChart, this.equityCurve);
    },

    renderBtCharts() {
      if (!this.btResult) return;
      makeEquityChart(this.$refs.btEquityChart, this.btResult.equity_curve || []);
      makeDrawdownChart(this.$refs.btDdChart, this.btResult.equity_curve || []);
    },

    // ── WebSocket ─────────────────────────────────────────────────────────────
    connectWS() {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws';
      const url = `${proto}://${location.host}/ws`;
      this.ws = new WebSocket(url);

      this.ws.onopen = () => {
        this.wsConnected = true;
        this.wsRetryDelay = 1000;
        this.addLog('INFO', 'WebSocket connected');
      };

      this.ws.onclose = () => {
        this.wsConnected = false;
        const delay = this.wsRetryDelay;
        this.addLog('WARN', `WebSocket disconnected — reconnecting in ${(delay / 1000).toFixed(0)}s`);
        setTimeout(() => this.connectWS(), delay);
        this.wsRetryDelay = Math.min(delay * 2, 30000);
      };

      this.ws.onerror = () => {
        this.wsConnected = false;
      };

      this.ws.onmessage = (e) => {
        try {
          const msg = JSON.parse(e.data);
          this.handleWsMsg(msg);
        } catch { /* ignore bad frames */ }
      };

      // Ping keepalive
      setInterval(() => {
        if (this.ws && this.ws.readyState === WebSocket.OPEN) {
          this.ws.send(JSON.stringify({ type: 'ping' }));
        }
      }, 20000);
    },

    handleWsMsg(msg) {
      if (msg.type === 'snapshot') {
        const d = msg.data;
        if (d.nodes) this.nodes = d.nodes;
        if (d.positions) this.positions = d.positions;
        if (d.portfolio) this.portfolio = { ...this.portfolio, ...d.portfolio };
      } else if (msg.type === 'event') {
        this.addLog('INFO', `[${msg.event_type}] ${JSON.stringify(msg.data).slice(0, 80)}`);
        if (msg.event_type === 'order_filled') this.fetchOrders();
      }
    },

    // ── Logs ──────────────────────────────────────────────────────────────────
    addLog(level, msg) {
      const now = new Date().toLocaleTimeString('en-US', { hour12: false });
      this.logs.unshift({ ts: now, level, msg });
      if (this.logs.length > 200) this.logs.pop();
    },

    clearLogs() { this.logs = []; },

    // ── Formatters ────────────────────────────────────────────────────────────
    fmtUSD, fmtPct, fmtTS,
    nodeStateClass, pnlClass,

    dotClass(s) {
      const m = { connected: 'running', disconnected: 'stopped', reconnecting: 'degraded' };
      return 'dot ' + (m[s] || 'stopped');
    },

    ruleBarW(rule) {
      const v = rule.current_value;
      if (!v) return 0;
      const n = parseFloat(v);
      const limit = parseFloat(rule.limit) || 100;
      return Math.min(Math.abs(n / limit) * 100, 100);
    },

    // ── Risk page ─────────────────────────────────────────────────────────────
    async openRiskPage() {
      this.nav('risk');
      for (const node of this.nodes) {
        await this.fetchRisk(node.exchange);
      }
    },

    // ── System page ───────────────────────────────────────────────────────────
    openSystemPage() {
      this.nav('system');
      this.fetchNodes();
    },

    // ── AI Console ────────────────────────────────────────────────────────────
    openAIPage() {
      this.nav('ai');
      this.loadAI();
    },

    async loadAI() {
      const ex = (this.nodes.find(n => n.state === 'RUNNING') || this.nodes[0] || {}).exchange || 'binance';
      try {
        const status = await get(`/ai/${ex}/status`);
        this.aiStatus = status;
        this.aiDecisions = status.recent_decisions || [];
      } catch (e) {
        console.warn('AI status load failed:', e);
      }
      try {
        this.aiAuditLog = await get(`/ai/${ex}/audit?n=20`);
      } catch (e) {
        console.warn('AI audit load failed:', e);
      }
    },

    async approveAction(actionId) {
      const ex = (this.nodes.find(n => n.state === 'RUNNING') || this.nodes[0] || {}).exchange || 'binance';
      try {
        await post(`/ai/${ex}/action/${actionId}`, { approve: true, reason: '' });
        await this.loadAI();
      } catch (e) {
        this.addLog('ERROR', `Approve action failed: ${e.message}`);
      }
    },

    async rejectAction(actionId) {
      const ex = (this.nodes.find(n => n.state === 'RUNNING') || this.nodes[0] || {}).exchange || 'binance';
      const reason = prompt('拒绝原因（可选）:') || 'manual_ui';
      try {
        await post(`/ai/${ex}/action/${actionId}`, { approve: false, reason });
        await this.loadAI();
      } catch (e) {
        this.addLog('ERROR', `Reject action failed: ${e.message}`);
      }
    },

    // ── Runtime Config (Track A) ──────────────────────────────────────────────
    openConfigPage() {
      this.nav('config');
    },

    async loadConfig() {
      const ex = (this.nodes.find(n => n.state === 'RUNNING') || this.nodes[0] || {}).exchange;
      if (!ex) return;
      try {
        const data = await get(`/config/${ex}`);
        this.runtimeConfig = data;
        // Initialize editable values from current params
        this.configEdits = { ...data.params };
      } catch (e) {
        this.addLog('WARN', `Config load failed: ${e.message}`);
      }
    },

    async saveConfig() {
      const ex = (this.nodes.find(n => n.state === 'RUNNING') || this.nodes[0] || {}).exchange;
      if (!ex) return;
      this.configSaving = true;
      try {
        // Convert all values to float
        const params = {};
        for (const [k, v] of Object.entries(this.configEdits)) {
          params[k] = parseFloat(v);
        }
        const data = await api('PUT', `/config/${ex}`, { params });
        this.runtimeConfig = data;
        this.configEdits = { ...data.params };
        this.addLog('INFO', `${ex}: 风控参数已更新`);
      } catch (e) {
        this.addLog('ERROR', `Config save failed: ${e.message}`);
      } finally {
        this.configSaving = false;
      }
    },

    async resetConfig() {
      const ex = (this.nodes.find(n => n.state === 'RUNNING') || this.nodes[0] || {}).exchange;
      if (!ex) return;
      try {
        const data = await api('DELETE', `/config/${ex}/reset`);
        this.runtimeConfig = data;
        this.configEdits = { ...data.params };
        this.addLog('INFO', `${ex}: 风控参数已重置为默认值`);
      } catch (e) {
        this.addLog('ERROR', `Config reset failed: ${e.message}`);
      }
    },

    configLabel(key) {
      const labels = {
        max_daily_loss_pct: '日最大亏损 % (R1)',
        single_risk_pct: '单笔最大风险 % (R2)',
        max_symbol_position_pct: '单品种最大仓位 % (R3)',
        symbol_daily_loss_pct: '单品种日亏损 % (R4)',
        max_margin_utilization: '保证金利用率上限 % (R5)',
        same_dir_exposure_pct: '同向暴露上限 % (R6)',
      };
      return labels[key] || key;
    },

    configRange(key) {
      const limits = {
        max_daily_loss_pct: [0.1, 50],
        single_risk_pct: [0.1, 20],
        max_symbol_position_pct: [1, 100],
        symbol_daily_loss_pct: [0.1, 20],
        max_margin_utilization: [10, 100],
        same_dir_exposure_pct: [1, 100],
      };
      return limits[key] || [0, 100];
    },

    // ── Trade Records (Track C) ───────────────────────────────────────────────
    openTradesPage() {
      this.nav('trades');
    },

    async loadTrades() {
      const ex = (this.nodes.find(n => n.state === 'RUNNING') || this.nodes[0] || {}).exchange;
      if (!ex) return;
      try {
        this.trades = await get(`/trades/${ex}?limit=50`);
      } catch (e) {
        this.addLog('WARN', `Trades load failed: ${e.message}`);
      }
    },

    toggleTrade(id) {
      this.tradesExpanded = { ...this.tradesExpanded, [id]: !this.tradesExpanded[id] };
    },

    fmtUptime(s) {
      if (s == null) return '—';
      const d = Math.floor(s / 86400);
      const h = Math.floor((s % 86400) / 3600);
      const m = Math.floor((s % 3600) / 60);
      if (d > 0) return `${d}d ${h}h ${m}m`;
      if (h > 0) return `${h}h ${m}m`;
      return `${m}m`;
    },

    fmtIso(s) {
      if (!s) return '—';
      try { return new Date(s).toLocaleString('zh-CN', { hour12: false }); }
      catch { return s; }
    },

    // ── Audit log formatters ────────────────────────────────────────────────
    auditEventLabel(eventType) {
      const map = {
        anomaly_detected: '异常检测',
        recommendation_received: 'AI 建议',
        action_executed: '动作执行',
        action_rejected: '动作拒绝',
        action_auto_approved: '自动批准',
        action_expired: '动作超时',
      };
      return map[eventType] || eventType;
    },

    auditEventIcon(eventType) {
      const map = {
        anomaly_detected: '🔍',
        recommendation_received: '💡',
        action_executed: '⚡',
        action_rejected: '❌',
        action_auto_approved: '✅',
        action_expired: '⏰',
      };
      return map[eventType] || '📋';
    },

    auditEventColor(eventType) {
      const map = {
        anomaly_detected: '#ffa502',
        recommendation_received: '#3b82f6',
        action_executed: '#00d4aa',
        action_rejected: '#ff4757',
        action_auto_approved: '#00d4aa',
        action_expired: '#8892a4',
      };
      return map[eventType] || 'var(--text-secondary)';
    },

    auditSummary(entry) {
      const d = entry.data || {};
      const t = entry.event_type;
      if (t === 'anomaly_detected') {
        const typeLabels = {
          high_rejection_rate: '信号拒绝率过高',
          max_drawdown_breach: '最大回撤突破',
          position_limit_breach: '持仓超限',
          consecutive_losses: '连续亏损',
        };
        const label = typeLabels[d.anomaly_type] || d.anomaly_type;
        const sev = ['', '低', '中', '高'][d.severity] || d.severity;
        const detail = d.data || {};
        let extra = '';
        if (detail.rate != null) extra = `  |  比率: ${(detail.rate * 100).toFixed(0)}%`;
        if (detail.drawdown != null) extra = `  |  回撤: ${(detail.drawdown * 100).toFixed(1)}%`;
        return `${label}  ·  严重度: ${sev}${extra}`;
      }
      if (t === 'recommendation_received') {
        const tierLabels = { 1: '自动执行', 2: '通知后执行', 3: '需审批' };
        return `${d.action_type || '—'}  ·  层级: T${d.tier} (${tierLabels[d.tier] || d.tier})  ·  ${d.reasoning || ''}`;
      }
      if (t === 'action_executed') {
        const tierLabels = { 1: '自动', 2: '通知', 3: '审批' };
        return `${d.action_type || '—'} [${d.action_id || '—'}]  ·  T${d.tier} ${tierLabels[d.tier] || ''}  ✓ 已执行`;
      }
      if (t === 'action_rejected') {
        return `[${d.action_id || '—'}]  拒绝原因: ${d.reason || '手动'}`;
      }
      if (t === 'action_auto_approved') {
        return `[${d.action_id || '—'}]  超时自动批准`;
      }
      if (t === 'action_expired') {
        return `[${d.action_id || '—'}]  超时自动拒绝`;
      }
      // Fallback: pretty key-value pairs
      return Object.entries(d).map(([k, v]) => `${k}: ${typeof v === 'object' ? JSON.stringify(v) : v}`).join('  ·  ');
    },

    tradeSummary() {
      const closed = this.trades.filter(t => !t.is_open);
      if (!closed.length) return null;
      const wins = closed.filter(t => (parseFloat(t.net_pnl) || 0) > 0).length;
      const total_pnl = closed.reduce((a, t) => a + (parseFloat(t.net_pnl) || 0), 0);
      return {
        total: closed.length,
        win_rate: closed.length ? (wins / closed.length * 100).toFixed(1) : 0,
        total_pnl: total_pnl.toFixed(2),
      };
    },
  },

  // ── Template ──────────────────────────────────────────────────────────────
  template: `
<!-- ── Login Screen ─────────────────────────────────────────────── -->
<div v-if="!authenticated" class="login-screen">
  <div class="login-box">
    <div class="login-logo">
      <div class="logo-mark" style="font-size:2rem;margin-bottom:8px">Z</div>
      <div style="font-size:1.4rem;font-weight:700;color:var(--text-primary)">Z<span style="color:var(--accent)">-Trade</span></div>
      <div style="color:var(--text-muted);font-size:0.85rem;margin-top:4px">OKX 自动化交易系统</div>
    </div>
    <div style="margin-top:32px">
      <div style="color:var(--text-secondary);font-size:0.85rem;margin-bottom:6px">API Key</div>
      <input
        v-model="loginKey"
        type="password"
        placeholder="输入管理 API Key..."
        style="width:100%;padding:10px 12px;background:var(--bg-card);border:1px solid var(--border);border-radius:6px;color:var(--text-primary);font-size:0.95rem;outline:none;box-sizing:border-box"
        @keyup.enter="doLogin"
        @input="loginError=''"
      />
      <div v-if="loginError" style="color:#ff4757;font-size:0.8rem;margin-top:6px">{{ loginError }}</div>
      <button
        class="btn"
        style="width:100%;margin-top:14px;padding:10px;font-size:0.95rem"
        @click="doLogin"
      >连接</button>
      <div style="color:var(--text-muted);font-size:0.75rem;margin-top:12px;text-align:center">
        未配置 ZTRADE_API_KEY 时直接点击连接即可
      </div>
    </div>
  </div>
</div>

<!-- ── Main Dashboard (authenticated) ───────────────────────────── -->
<div v-else class="layout">

  <!-- ── Sidebar ──────────────────────────────────────────────── -->
  <aside class="sidebar">
    <div class="sidebar-logo">
      <div class="logo-mark">Z</div>
      <div class="logo-text">Z<span>-Trade</span></div>
    </div>

    <nav class="sidebar-nav">
      <div class="nav-section">监控</div>
      <div class="nav-item" :class="{active: page==='dashboard'}" @click="nav('dashboard')">
        <span class="nav-icon">⬛</span><span class="nav-label">总览</span>
      </div>
      <div class="nav-item" :class="{active: page==='positions'}" @click="nav('positions')">
        <span class="nav-icon">📈</span><span class="nav-label">持仓</span>
        <span class="nav-badge" v-if="openPositionsCount">{{openPositionsCount}}</span>
      </div>
      <div class="nav-item" :class="{active: page==='orders'}" @click="nav('orders')">
        <span class="nav-icon">📋</span><span class="nav-label">订单</span>
      </div>
      <div class="nav-item" :class="{active: page==='trades'}" @click="openTradesPage()">
        <span class="nav-icon">📝</span><span class="nav-label">交易记录</span>
      </div>
      <div class="nav-item" :class="{active: page==='risk'}" @click="openRiskPage()">
        <span class="nav-icon">🛡</span><span class="nav-label">风控</span>
      </div>

      <div class="nav-section">配置</div>
      <div class="nav-item" :class="{active: page==='config'}" @click="openConfigPage()">
        <span class="nav-icon">⚙</span><span class="nav-label">参数配置</span>
      </div>

      <div class="nav-section">工具</div>
      <div class="nav-item" :class="{active: page==='backtest'}" @click="nav('backtest')">
        <span class="nav-icon">🔬</span><span class="nav-label">回测</span>
      </div>
      <div class="nav-item" :class="{active: page==='system'}" @click="openSystemPage()">
        <span class="nav-icon">🖥</span><span class="nav-label">系统</span>
      </div>
      <div class="nav-item" :class="{active: page==='ai'}" @click="openAIPage()">
        <span class="nav-icon">🤖</span><span class="nav-label">AI 控制台</span>
        <span class="nav-badge" v-if="aiStatus && aiStatus.pending_count > 0">{{aiStatus.pending_count}}</span>
      </div>
    </nav>

    <div class="sidebar-footer">
      <div class="ws-status">
        <span :class="wsConnected ? 'dot ws' : 'dot ws off'"></span>
        {{ wsConnected ? 'Live' : 'Offline' }}
      </div>
      <div style="margin-top:8px;display:flex;align-items:center;gap:8px">
        <span style="color:var(--text-muted);font-size:0.75rem">v1.0.0</span>
        <button class="btn btn-ghost btn-sm" style="margin-left:auto;font-size:0.75rem;padding:2px 8px" @click="doLogout">退出</button>
      </div>
    </div>
  </aside>

  <!-- ── Main ─────────────────────────────────────────────────── -->
  <div class="main">

    <!-- Top bar -->
    <header class="topbar">
      <div class="topbar-title">
        {{ {dashboard:'总览', positions:'持仓', orders:'订单', trades:'交易记录', risk:'风控', config:'参数配置', backtest:'回测', system:'系统控制', ai:'AI 控制台'}[page] }}
      </div>
      <div class="topbar-spacer"></div>
      <div class="node-chip" v-for="n in nodes" :key="n.exchange">
        <span :class="'dot ' + nodeStateClass(n.state)"></span>
        {{ n.exchange }} — {{ n.mode }}
        <span class="badge" :class="nodeStateClass(n.state)" style="margin-left:4px">{{ n.state }}</span>
      </div>
      <div class="node-chip" v-if="!nodes.length" style="color:var(--text-muted)">
        <span class="dot"></span> 无节点
      </div>
    </header>

    <!-- Content -->
    <main class="content">

      <!-- ════════════ DASHBOARD ════════════ -->
      <div v-show="page==='dashboard'">
        <div class="grid-4">
          <div class="stat-card">
            <div class="stat-label">账户净值</div>
            <div class="stat-value">{{ fmtUSD(totalEquity) }}</div>
            <div class="stat-sub text-muted">所有节点合计</div>
          </div>
          <div class="stat-card">
            <div class="stat-label">今日盈亏</div>
            <div class="stat-value" :class="pnlClass(todayPnl)">{{ fmtUSD(todayPnl) }}</div>
            <div class="stat-sub text-muted">已实现</div>
          </div>
          <div class="stat-card">
            <div class="stat-label">持仓数</div>
            <div class="stat-value">{{ openPositionsCount }}</div>
            <div class="stat-sub text-muted">开仓中</div>
          </div>
          <div class="stat-card">
            <div class="stat-label">运行节点</div>
            <div class="stat-value text-green">{{ runningNodeCount }}</div>
            <div class="stat-sub text-muted">共 {{ nodes.length }} 个</div>
          </div>
        </div>

        <div class="grid-2">
          <div class="card">
            <div class="card-title">权益曲线</div>
            <div class="chart-box" ref="dashChart">
              <div class="empty" v-if="!equityCurve.length">暂无权益数据 — 运行回测后可见</div>
            </div>
          </div>
          <div class="card">
            <div class="card-title">当前持仓</div>
            <div v-if="positions.length">
              <table>
                <thead><tr>
                  <th>标的</th><th>策略</th><th>方向</th><th class="text-right">数量</th><th class="text-right">均价</th><th class="text-right">浮盈</th>
                </tr></thead>
                <tbody>
                  <tr v-for="p in positions.slice(0,8)" :key="p.instrument_id + p.strategy_id">
                    <td class="text-blue">{{ p.instrument_id }}</td>
                    <td class="text-muted">{{ p.strategy_id }}</td>
                    <td><span class="badge" :class="p.side.toLowerCase()">{{ p.side }}</span></td>
                    <td class="text-right">{{ p.quantity }}</td>
                    <td class="text-right">{{ fmtUSD(p.avg_entry_price) }}</td>
                    <td class="text-right" :class="pnlClass(p.unrealized_pnl)">{{ fmtUSD(p.unrealized_pnl) }}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div class="empty" v-else>暂无持仓</div>
          </div>
        </div>

        <!-- Recent orders -->
        <div class="card">
          <div class="card-title">最近订单</div>
          <div class="table-wrap" v-if="orders.length">
            <table>
              <thead><tr>
                <th>时间</th><th>标的</th><th>类型</th><th>方向</th><th class="text-right">数量</th><th class="text-right">价格</th><th>状态</th>
              </tr></thead>
              <tbody>
                <tr v-for="o in orders.slice(0,8)" :key="o.client_order_id">
                  <td class="text-muted">{{ fmtTS(o.ts_event) }}</td>
                  <td class="text-blue">{{ o.instrument_id }}</td>
                  <td class="text-muted">{{ o.order_type }}</td>
                  <td><span class="badge" :class="o.side.toLowerCase()">{{ o.side }}</span></td>
                  <td class="text-right">{{ o.quantity }}</td>
                  <td class="text-right">{{ o.price ? fmtUSD(o.price) : '—' }}</td>
                  <td><span class="badge" :class="o.status.toLowerCase()">{{ o.status }}</span></td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="empty" v-else>暂无订单记录</div>
        </div>
      </div>

      <!-- ════════════ POSITIONS ════════════ -->
      <div v-show="page==='positions'">
        <div class="page-header">
          <div class="page-title">开仓持仓</div>
          <div class="page-sub">{{ positions.length }} 个活跃持仓</div>
        </div>
        <div class="card">
          <div class="table-wrap" v-if="positions.length">
            <table>
              <thead><tr>
                <th>标的</th><th>策略</th><th>方向</th><th class="text-right">数量</th>
                <th class="text-right">开仓均价</th><th class="text-right">浮动盈亏</th><th>止损价</th>
              </tr></thead>
              <tbody>
                <tr v-for="p in positions" :key="p.instrument_id+p.strategy_id">
                  <td class="text-blue">{{ p.instrument_id }}</td>
                  <td class="text-muted">{{ p.strategy_id }}</td>
                  <td><span class="badge" :class="p.side.toLowerCase()">{{ p.side }}</span></td>
                  <td class="text-right">{{ p.quantity }}</td>
                  <td class="text-right">{{ fmtUSD(p.avg_entry_price) }}</td>
                  <td class="text-right" :class="pnlClass(p.unrealized_pnl)">{{ fmtUSD(p.unrealized_pnl) }}</td>
                  <td class="text-muted">{{ p.stop_loss ? fmtUSD(p.stop_loss) : '—' }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="empty" v-else>暂无开仓持仓</div>
        </div>
      </div>

      <!-- ════════════ ORDERS ════════════ -->
      <div v-show="page==='orders'">
        <div class="page-header">
          <div class="page-title">订单记录</div>
          <div class="page-sub">最近 {{ orders.length }} 笔</div>
          <div style="margin-left:auto">
            <button class="btn btn-ghost btn-sm" @click="fetchOrders()">刷新</button>
          </div>
        </div>
        <div class="card">
          <div class="table-wrap" v-if="orders.length">
            <table>
              <thead><tr>
                <th>时间</th><th>订单ID</th><th>标的</th><th>策略</th><th>类型</th>
                <th>方向</th><th class="text-right">数量</th><th class="text-right">价格</th><th>状态</th>
              </tr></thead>
              <tbody>
                <tr v-for="o in orders" :key="o.client_order_id">
                  <td class="text-muted">{{ fmtTS(o.ts_event) }}</td>
                  <td class="text-muted" style="font-size:10px">{{ o.client_order_id.slice(-8) }}</td>
                  <td class="text-blue">{{ o.instrument_id }}</td>
                  <td class="text-muted">{{ o.strategy_id }}</td>
                  <td>{{ o.order_type }}</td>
                  <td><span class="badge" :class="o.side.toLowerCase()">{{ o.side }}</span></td>
                  <td class="text-right">{{ o.quantity }}</td>
                  <td class="text-right">{{ o.price ? fmtUSD(o.price) : '—' }}</td>
                  <td><span class="badge" :class="o.status.toLowerCase()">{{ o.status }}</span></td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="empty" v-else>暂无订单记录</div>
        </div>
      </div>

      <!-- ════════════ RISK ════════════ -->
      <div v-show="page==='risk'">
        <div class="page-header">
          <div class="page-title">风控引擎</div>
        </div>

        <div v-for="(risk, exchange) in riskData" :key="exchange" style="margin-bottom:16px">
          <div class="card">
            <div style="display:flex; align-items:center; gap:10px; margin-bottom:14px">
              <div class="card-title" style="margin:0">{{ exchange }}</div>
              <span class="badge" :class="risk.engine_state.toLowerCase()">{{ risk.engine_state }}</span>
              <span class="text-muted" style="margin-left:auto; font-size:11px">
                日盈亏: <span :class="pnlClass(risk.daily_pnl_pct)">{{ fmtPct(risk.daily_pnl_pct) }}</span>
                &nbsp;·&nbsp;
                保证金占用: {{ risk.margin_usage_pct.toFixed(1) }}%
              </span>
            </div>

            <!-- Overall progress bars -->
            <div style="display:grid; grid-template-columns:1fr 1fr; gap:10px; margin-bottom:14px">
              <div>
                <div style="display:flex; justify-content:space-between; font-size:11px; color:var(--text-muted); margin-bottom:4px">
                  <span>日亏损</span><span>限制 -5%</span>
                </div>
                <div class="progress-bar" style="flex:none; width:100%; height:8px">
                  <div class="progress-fill" :class="risk.daily_pnl_pct <= -4 ? 'fail' : 'pass'"
                    :style="{width: Math.min(Math.abs(risk.daily_pnl_pct)/5*100,100)+'%'}"></div>
                </div>
              </div>
              <div>
                <div style="display:flex; justify-content:space-between; font-size:11px; color:var(--text-muted); margin-bottom:4px">
                  <span>保证金占用</span><span>限制 80%</span>
                </div>
                <div class="progress-bar" style="flex:none; width:100%; height:8px">
                  <div class="progress-fill" :class="risk.margin_usage_pct >= 70 ? 'fail' : 'pass'"
                    :style="{width: Math.min(risk.margin_usage_pct/80*100,100)+'%'}"></div>
                </div>
              </div>
            </div>

            <!-- Rule list -->
            <div v-for="r in risk.rules" :key="r.rule_id" class="risk-rule">
              <span class="badge" :class="r.status.toLowerCase()" style="width:38px; text-align:center">{{ r.status }}</span>
              <span class="risk-rule-name">{{ r.rule_id }} — {{ r.name }}</span>
              <div class="progress-bar" v-if="r.current_value">
                <div class="progress-fill" :class="r.status.toLowerCase()" :style="{width: ruleBarW(r)+'%'}"></div>
              </div>
              <span class="risk-rule-value" :class="r.status==='FAIL'?'text-red':r.status==='WARN'?'text-yellow':'text-muted'">
                {{ r.current_value || '—' }}
              </span>
              <span class="risk-rule-limit">{{ r.limit || '' }}</span>
            </div>
          </div>
        </div>

        <div class="empty" v-if="!Object.keys(riskData).length">
          无法获取风控数据 — 节点未在进程内注册
        </div>
      </div>

      <!-- ════════════ BACKTEST ════════════ -->
      <div v-show="page==='backtest'">
        <div class="page-header">
          <div class="page-title">历史回测</div>
        </div>

        <div class="card" style="margin-bottom:16px">
          <div class="card-title">参数配置</div>
          <div class="form-row cols-4">
            <div class="form-group">
              <label class="form-label">策略</label>
              <select v-model="bt.strategy"><option value="ma_cross">MA Cross</option></select>
            </div>
            <div class="form-group">
              <label class="form-label">标的</label>
              <input v-model="bt.instrument_id" placeholder="BTCUSDT" />
            </div>
            <div class="form-group">
              <label class="form-label">周期</label>
              <select v-model="bt.interval">
                <option>1m</option><option>5m</option><option>15m</option><option>1h</option>
              </select>
            </div>
            <div class="form-group">
              <label class="form-label">杠杆</label>
              <input v-model.number="bt.leverage" type="number" min="1" max="100" />
            </div>
          </div>
          <div class="form-row cols-4">
            <div class="form-group">
              <label class="form-label">开始日期</label>
              <input v-model="bt.start" type="date" />
            </div>
            <div class="form-group">
              <label class="form-label">结束日期</label>
              <input v-model="bt.end" type="date" />
            </div>
            <div class="form-group">
              <label class="form-label">初始资金 (USD)</label>
              <input v-model.number="bt.balance" type="number" />
            </div>
            <div class="form-group" style="justify-content:flex-end; padding-top:18px">
              <button class="btn btn-primary" @click="runBacktest()" :disabled="btRunning">
                <span class="spinner" v-if="btRunning"></span>
                {{ btRunning ? '运行中...' : '运行回测 →' }}
              </button>
            </div>
          </div>
          <div v-if="btError" style="color:var(--red); font-size:12px; margin-top:8px">错误: {{ btError }}</div>
        </div>

        <!-- Results -->
        <div v-if="btResult">
          <div class="backtest-metric-row">
            <div class="bm-card">
              <div class="bm-label">总收益</div>
              <div class="bm-value" :class="pnlClass(btResult.total_return_pct)">{{ fmtPct(btResult.total_return_pct) }}</div>
            </div>
            <div class="bm-card">
              <div class="bm-label">最大回撤</div>
              <div class="bm-value text-red">-{{ Math.abs(btResult.max_drawdown_pct).toFixed(2) }}%</div>
            </div>
            <div class="bm-card">
              <div class="bm-label">Sharpe</div>
              <div class="bm-value" :class="btResult.sharpe_ratio > 1 ? 'text-green' : 'text-yellow'">
                {{ btResult.sharpe_ratio != null ? btResult.sharpe_ratio.toFixed(3) : 'N/A' }}
              </div>
            </div>
            <div class="bm-card">
              <div class="bm-label">Sortino</div>
              <div class="bm-value text-blue">{{ btResult.sortino_ratio != null ? btResult.sortino_ratio.toFixed(3) : 'N/A' }}</div>
            </div>
            <div class="bm-card">
              <div class="bm-label">Calmar</div>
              <div class="bm-value">{{ btResult.calmar_ratio != null ? btResult.calmar_ratio.toFixed(3) : 'N/A' }}</div>
            </div>
            <div class="bm-card">
              <div class="bm-label">胜率</div>
              <div class="bm-value text-green">{{ fmtPct(btResult.win_rate_pct) }}</div>
            </div>
            <div class="bm-card">
              <div class="bm-label">交易次数</div>
              <div class="bm-value">{{ btResult.num_trades }}</div>
            </div>
            <div class="bm-card">
              <div class="bm-label">信号拒绝率</div>
              <div class="bm-value text-yellow">{{ fmtPct(btResult.signal_rejection_rate_pct) }}</div>
            </div>
          </div>

          <div class="grid-2">
            <div class="card">
              <div class="card-title">权益曲线</div>
              <div class="chart-box" ref="btEquityChart">
                <div class="empty" v-if="!btResult.equity_curve.length">无数据</div>
              </div>
            </div>
            <div class="card">
              <div class="card-title">回撤曲线</div>
              <div class="chart-box" ref="btDdChart">
                <div class="empty" v-if="!btResult.equity_curve.length">无数据</div>
              </div>
            </div>
          </div>
        </div>
      </div>

      <!-- ════════════ SYSTEM ════════════ -->
      <div v-show="page==='system'">
        <div class="page-header">
          <div class="page-title">系统控制</div>
          <button class="btn btn-ghost btn-sm" style="margin-left:auto" @click="fetchNodes()">刷新</button>
        </div>

        <!-- Node cards -->
        <div v-if="nodes.length">
          <div class="node-card" v-for="n in nodes" :key="n.exchange">
            <div class="node-card-header">
              <span :class="'dot ' + nodeStateClass(n.state)"></span>
              <span class="node-name">{{ n.exchange }}</span>
              <span class="badge" :class="nodeStateClass(n.state)">{{ n.state }}</span>
              <span class="node-mode">{{ n.mode }} 模式</span>
              <span class="node-hb" v-if="n.heartbeat_ago_s != null">
                心跳: {{ n.heartbeat_ago_s.toFixed(0) }}s 前
              </span>
            </div>

            <!-- Connections -->
            <div class="conn-grid">
              <div class="conn-item">
                <span :class="dotClass(n.connections?.market_ws)"></span> 行情 WS
                <span style="color:var(--text-muted);font-size:10px;margin-left:4px">{{n.connections?.market_ws}}</span>
              </div>
              <div class="conn-item">
                <span :class="dotClass(n.connections?.private_ws)"></span> 私有 WS
                <span style="color:var(--text-muted);font-size:10px;margin-left:4px">{{n.connections?.private_ws}}</span>
              </div>
              <div class="conn-item">
                <span :class="dotClass(n.connections?.redis)"></span> Redis
                <span style="color:var(--text-muted);font-size:10px;margin-left:4px">{{n.connections?.redis}}</span>
              </div>
            </div>

            <!-- Symbols + Uptime -->
            <div style="margin:10px 0; display:flex; align-items:center; gap:10px; flex-wrap:wrap">
              <span style="color:var(--text-muted); font-size:11px">订阅标的:</span>
              <span v-for="sym in (n.symbols || [])" :key="sym"
                style="background:var(--bg-card);border:1px solid var(--border);border-radius:4px;padding:1px 8px;font-size:11px;color:var(--accent)">
                {{ sym }}
              </span>
              <span v-if="!(n.symbols || []).length" style="color:var(--text-muted);font-size:11px">—</span>
              <span v-if="n.uptime_s != null" style="margin-left:auto;color:var(--text-muted);font-size:11px">
                运行时长: {{ fmtUptime(n.uptime_s) }}
              </span>
            </div>

            <!-- Commands -->
            <div class="btn-group">
              <button class="btn btn-ghost btn-sm" @click="askCommand(n.exchange, 'PAUSE')"
                      :disabled="n.state !== 'RUNNING'">
                ⏸ 暂停
              </button>
              <button class="btn btn-ghost btn-sm" @click="askCommand(n.exchange, 'RESUME')"
                      :disabled="n.state !== 'DEGRADED'">
                ▶ 恢复
              </button>
              <button class="btn btn-warn btn-sm" @click="askCommand(n.exchange, 'RESTART')">
                ↺ 重启
              </button>
              <button class="btn btn-danger btn-sm" @click="askCommand(n.exchange, 'SHUTDOWN')">
                ⏻ 关闭
              </button>
            </div>
          </div>
        </div>
        <div class="empty" v-else>无节点在线</div>

        <!-- Log stream -->
        <div class="card" style="margin-top:16px">
          <div style="display:flex; align-items:center; margin-bottom:10px">
            <div class="card-title" style="margin:0">实时日志</div>
            <div style="margin-left:auto; display:flex; gap:6px">
              <div class="ws-status"><span :class="wsConnected?'dot ws':'dot ws off'"></span>WebSocket</div>
              <button class="btn btn-ghost btn-sm" @click="clearLogs()">清空</button>
            </div>
          </div>
          <div class="log-stream">
            <div class="log-line" v-for="(l, i) in logs" :key="i">
              <span class="log-ts">{{ l.ts }}</span>
              <span :class="'log-lvl-' + l.level">{{ l.level.padEnd(5) }}</span>&nbsp;
              <span class="log-msg">{{ l.msg }}</span>
            </div>
            <div class="empty" v-if="!logs.length">等待日志...</div>
          </div>
        </div>
      </div>

      <!-- ════════════ TRADE RECORDS ════════════ -->
      <div v-show="page==='trades'">
        <div class="page-header">
          <div class="page-title">交易记录</div>
          <div class="page-sub">完整决策链：信号 → 风控 → 执行 → 结果</div>
          <button class="btn btn-ghost btn-sm" style="margin-left:auto" @click="loadTrades()">刷新</button>
        </div>

        <!-- Summary cards -->
        <div class="grid-4" v-if="tradeSummary()">
          <div class="stat-card">
            <div class="stat-label">已关闭交易</div>
            <div class="stat-value">{{ tradeSummary().total }}</div>
          </div>
          <div class="stat-card">
            <div class="stat-label">胜率</div>
            <div class="stat-value text-green">{{ tradeSummary().win_rate }}%</div>
          </div>
          <div class="stat-card">
            <div class="stat-label">净盈亏</div>
            <div class="stat-value" :class="pnlClass(tradeSummary().total_pnl)">
              {{ fmtUSD(tradeSummary().total_pnl) }}
            </div>
          </div>
          <div class="stat-card">
            <div class="stat-label">开仓中</div>
            <div class="stat-value text-blue">{{ trades.filter(t=>t.is_open).length }}</div>
          </div>
        </div>

        <!-- Trade list -->
        <div class="card">
          <div class="table-wrap" v-if="trades.length">
            <table>
              <thead><tr>
                <th>状态</th><th>标的</th><th>策略</th><th>方向</th>
                <th>开仓时间</th><th class="text-right">成交均价</th>
                <th class="text-right">净盈亏</th><th>AI干预</th><th></th>
              </tr></thead>
              <tbody>
                <template v-for="t in trades" :key="t.trade_id">
                  <tr @click="toggleTrade(t.trade_id)" style="cursor:pointer">
                    <td>
                      <span v-if="t.is_open" style="color:#ffa502;font-size:11px">● 持仓中</span>
                      <span v-else style="color:#8892a4;font-size:11px">○ 已关闭</span>
                    </td>
                    <td class="text-blue">{{ t.instrument_id }}</td>
                    <td class="text-muted">{{ t.strategy_id }}</td>
                    <td><span class="badge" :class="t.side.toLowerCase()">{{ t.side }}</span></td>
                    <td class="text-muted" style="font-size:11px">{{ fmtIso(t.open_time) }}</td>
                    <td class="text-right">{{ fmtUSD(t.entry_price) }}</td>
                    <td class="text-right" :class="t.net_pnl != null ? pnlClass(t.net_pnl) : ''">
                      {{ t.net_pnl != null ? fmtUSD(t.net_pnl) : '持仓中' }}
                    </td>
                    <td>
                      <span v-if="t.ai_action" style="color:#ffa502;font-size:11px">{{ t.ai_action }}</span>
                      <span v-else style="color:var(--text-muted);font-size:11px">—</span>
                    </td>
                    <td style="color:var(--text-muted);font-size:11px">
                      {{ tradesExpanded[t.trade_id] ? '▲' : '▼' }}
                    </td>
                  </tr>
                  <!-- Expanded decision chain row -->
                  <tr v-if="tradesExpanded[t.trade_id]" :key="t.trade_id+'_detail'">
                    <td colspan="9" style="background:var(--bg-panel);padding:12px 16px">
                      <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:12px;font-size:12px">
                        <div>
                          <div style="color:var(--text-muted);margin-bottom:4px">信号来源</div>
                          <div>{{ t.signal_source }}</div>
                        </div>
                        <div>
                          <div style="color:var(--text-muted);margin-bottom:4px">风控结果</div>
                          <div :style="{color: t.risk_decision==='APPROVED'?'#00d4aa':t.risk_decision==='REDUCED'?'#ffa502':'#ff4757'}">
                            {{ t.risk_decision }}
                          </div>
                        </div>
                        <div>
                          <div style="color:var(--text-muted);margin-bottom:4px">平仓价 / 时间</div>
                          <div>{{ t.exit_price ? fmtUSD(t.exit_price) : '—' }}</div>
                          <div style="color:var(--text-muted);font-size:10px">{{ t.close_time ? fmtIso(t.close_time) : '未平仓' }}</div>
                        </div>
                        <div>
                          <div style="color:var(--text-muted);margin-bottom:4px">手续费 / 毛盈亏</div>
                          <div>{{ t.commission != null ? fmtUSD(t.commission) : '—' }}</div>
                          <div :class="t.realized_pnl != null ? pnlClass(t.realized_pnl) : ''">
                            {{ t.realized_pnl != null ? fmtUSD(t.realized_pnl) : '—' }}
                          </div>
                        </div>
                      </div>
                    </td>
                  </tr>
                </template>
              </tbody>
            </table>
          </div>
          <div class="empty" v-else>暂无交易记录 — 开仓后显示决策链</div>
        </div>
      </div>

      <!-- ════════════ PARAM CONFIG ════════════ -->
      <div v-show="page==='config'">
        <div class="page-header">
          <div class="page-title">参数配置</div>
          <div class="page-sub">运行时热更新 — 无需重启进程即可生效</div>
          <button class="btn btn-ghost btn-sm" style="margin-left:auto;margin-right:8px" @click="resetConfig()">恢复默认</button>
          <button class="btn btn-primary btn-sm" @click="saveConfig()" :disabled="configSaving">
            <span class="spinner" v-if="configSaving"></span>
            {{ configSaving ? '保存中...' : '保存' }}
          </button>
        </div>

        <div v-if="runtimeConfig" class="card">
          <div class="card-title">风控规则参数</div>
          <div style="display:grid;gap:20px;margin-top:8px">
            <div v-for="(val, key) in runtimeConfig.params" :key="key"
                 style="display:grid;grid-template-columns:240px 1fr 80px;align-items:center;gap:16px">
              <div>
                <div style="font-size:13px;color:var(--text-primary)">{{ configLabel(key) }}</div>
                <div style="font-size:11px;color:var(--text-muted)">范围: {{ configRange(key)[0] }} ~ {{ configRange(key)[1] }}%</div>
              </div>
              <div style="display:flex;align-items:center;gap:10px">
                <input type="range"
                  :min="configRange(key)[0]" :max="configRange(key)[1]" :step="0.1"
                  v-model.number="configEdits[key]"
                  style="flex:1;accent-color:var(--accent)"
                />
              </div>
              <div>
                <input type="number"
                  :min="configRange(key)[0]" :max="configRange(key)[1]" :step="0.1"
                  v-model.number="configEdits[key]"
                  style="width:72px;text-align:right;padding:4px 6px;background:var(--bg-card);border:1px solid var(--border);border-radius:4px;color:var(--text-primary);font-size:13px"
                />
              </div>
            </div>
          </div>

          <div style="margin-top:20px;padding-top:16px;border-top:1px solid var(--border);display:flex;justify-content:space-between;align-items:center">
            <div style="color:var(--text-muted);font-size:12px">
              连接节点: {{ runtimeConfig.exchange }} · 修改后立即对新信号生效
            </div>
            <div style="display:flex;gap:8px">
              <button class="btn btn-ghost btn-sm" @click="loadConfig()">刷新</button>
              <button class="btn btn-ghost btn-sm" @click="resetConfig()">恢复默认</button>
              <button class="btn btn-primary btn-sm" @click="saveConfig()" :disabled="configSaving">
                {{ configSaving ? '保存中...' : '保存生效' }}
              </button>
            </div>
          </div>
        </div>
        <div class="empty" v-else>节点未在线 — 请先启动 TradingNode</div>
      </div>

      <!-- ════════════ AI CONSOLE ════════════ -->
      <div v-show="page==='ai'">
        <div class="page-header">
          <div class="page-title">AI 自治控制台</div>
          <button class="btn btn-ghost btn-sm" style="margin-left:auto" @click="loadAI()">刷新</button>
        </div>

        <!-- Status cards -->
        <div class="stats-grid" v-if="aiStatus">
          <div class="stat-card">
            <div class="stat-label">AI 引擎</div>
            <div class="stat-value" :style="{color: aiStatus.enabled ? '#00d4aa' : '#ff4757'}">
              {{ aiStatus.enabled ? '运行中' : '未启动' }}
            </div>
          </div>
          <div class="stat-card">
            <div class="stat-label">Telegram</div>
            <div class="stat-value" :style="{color: aiStatus.telegram_active ? '#00d4aa' : '#8892a4'}">
              {{ aiStatus.telegram_active ? '已连接' : '未配置' }}
            </div>
          </div>
          <div class="stat-card">
            <div class="stat-label">LLM</div>
            <div class="stat-value" :style="{color: aiStatus.llm_active ? '#00d4aa' : '#8892a4'}">
              {{ aiStatus.llm_active ? '已激活' : '规则模式' }}
            </div>
          </div>
          <div class="stat-card">
            <div class="stat-label">待审批</div>
            <div class="stat-value" :style="{color: aiStatus.pending_count > 0 ? '#ffa502' : '#8892a4'}">
              {{ aiStatus.pending_count }}
            </div>
          </div>
        </div>
        <div class="empty" v-if="!aiStatus">AI 引擎未注册，请先启动 TradingNode</div>

        <!-- Pending actions requiring approval -->
        <div class="panel" v-if="aiDecisions.filter(d => d.status === 'PENDING').length > 0">
          <div class="panel-header">⚠️ 待审批操作</div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>ID</th><th>级别</th><th>类型</th><th>原因</th><th>等待</th><th>操作</th></tr></thead>
              <tbody>
                <tr v-for="d in aiDecisions.filter(d => d.status === 'PENDING')" :key="d.action_id">
                  <td><code style="font-size:0.8em">{{ d.action_id }}</code></td>
                  <td><span :style="{color: d.tier===3?'#ff4757':d.tier===2?'#ffa502':'#00d4aa',fontWeight:'bold'}">T{{ d.tier }}</span></td>
                  <td>{{ d.action_type }}</td>
                  <td style="max-width:240px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--text-muted)">{{ d.reasoning }}</td>
                  <td style="color:var(--text-muted)">{{ d.age_s ? Math.round(d.age_s) + 's' : '-' }}</td>
                  <td>
                    <button class="btn btn-sm" style="background:#00d4aa;margin-right:4px" @click="approveAction(d.action_id)">✅ 批准</button>
                    <button class="btn btn-sm btn-danger" @click="rejectAction(d.action_id)">❌ 拒绝</button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- All recent decisions -->
        <div class="panel" v-if="aiDecisions.length > 0">
          <div class="panel-header">最近决策 ({{ aiDecisions.length }})</div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>ID</th><th>级别</th><th>类型</th><th>状态</th><th>原因</th></tr></thead>
              <tbody>
                <tr v-for="d in aiDecisions" :key="d.action_id">
                  <td><code style="font-size:0.8em">{{ d.action_id }}</code></td>
                  <td>T{{ d.tier }}</td>
                  <td>{{ d.action_type }}</td>
                  <td :style="{color: d.status==='EXECUTED'?'#00d4aa':d.status==='PENDING'?'#ffa502':'#8892a4'}">{{ d.status }}</td>
                  <td style="max-width:300px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--text-muted);font-size:0.85em">{{ d.reasoning }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- Audit log -->
        <div class="panel">
          <div class="panel-header">审计日志（最近 20 条）</div>
          <div class="table-wrap">
            <table>
              <thead><tr><th style="width:100px">时间</th><th style="width:120px">事件</th><th>摘要</th></tr></thead>
              <tbody>
                <tr v-for="(entry, idx) in aiAuditLog" :key="idx">
                  <td style="color:var(--text-muted);white-space:nowrap;font-size:0.85em">
                    {{ entry.ts ? new Date(entry.ts).toLocaleTimeString('zh-CN', {hour12:false}) : '-' }}
                  </td>
                  <td style="white-space:nowrap">
                    <span :style="{color: auditEventColor(entry.event_type)}">
                      {{ auditEventIcon(entry.event_type) }} {{ auditEventLabel(entry.event_type) }}
                    </span>
                  </td>
                  <td style="color:var(--text-secondary);font-size:0.85em;max-width:500px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap"
                      :title="JSON.stringify(entry.data, null, 2)">
                    {{ auditSummary(entry) }}
                  </td>
                </tr>
                <tr v-if="!aiAuditLog.length">
                  <td colspan="3" class="empty">暂无审计记录</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>

    </main>
  </div>

  <!-- ── Confirm Dialog ────────────────────────────────────────── -->
  <div class="modal-overlay" v-if="confirm.show" @click.self="confirm.show=false">
    <div class="modal-box">
      <div class="modal-title">{{ confirm.title }}</div>
      <div class="modal-msg">{{ confirm.msg }}</div>
      <div class="modal-actions">
        <button class="btn btn-ghost" @click="confirm.show=false">取消</button>
        <button class="btn btn-danger" @click="confirm.ok && confirm.ok()">确认</button>
      </div>
    </div>
  </div>

</div>
`,
}).mount('#app');
