# M07: DecisionStore -- 可执行技术方案

**模块编号**: M07
**依赖**: M01 (node_id, enums, constants)
**被依赖**: M03 (SignalEngine写入), M04 (RiskEngine写入), M05 (ExecutionEngine写入), M09 (WebAPI读取)
**预估工时**: 3-4h
**涉及文件**: 1 个修改 (`decision_store.py`) + 1 个新建 (`alert_store.py`)

---

## 1. 模块职责

```
┌──────────────────────────────────────────────────────────────────────┐
│                         DecisionStore                                │
│                                                                      │
│  ┌──────────────┐  ┌──────────────────┐  ┌────────────────────┐     │
│  │ signal_traces │  │ risk_check_traces │  │   order_intents    │     │
│  │  (信号溯源)   │  │  (风控检查明细)    │  │   (订单意图)       │     │
│  └──────┬───────┘  └────────┬─────────┘  └─────────┬──────────┘     │
│         │ 1:1 via trace_id  │ 1:1 via signal_id    │                │
│         └───────────────────┴──────────────────────┘                │
│                                                                      │
│  ┌──────────────────┐  ┌──────────────────┐                         │
│  │  bracket_orders   │  │  alert_history    │                        │
│  │  (TP/SL追踪)      │  │  (告警历史,新建)   │                        │
│  └──────────────────┘  └──────────────────┘                         │
│                                                                      │
│  并发模型:                                                            │
│    写端: TradingNode._decision_loop (主线程, 单写者)                    │
│    读端: WebAPI HTTP 请求 (多线程, 多读者)                               │
│    隔离: WAL + busy_timeout=5000 + 只读连接池                           │
└──────────────────────────────────────────────────────────────────────┘
```

**核心职责**:
1. **三表持久化**: signal_traces + risk_check_traces + order_intents 决策全链路
2. **bracket_orders 追踪**: TP/SL 订单状态与距离
3. **alert_history 持久化**: 告警记录存储与查询
4. **并发管理**: TradingNode 写 + WebAPI 读的安全并发
5. **三表 JOIN 查询**: DecisionLab 需要的完整因果链
6. **数据导出**: CSV/JSON 格式导出

**不负责**:
- 决策逻辑（由 SignalEngine, RiskEngine 负责）
- Redis 状态同步（由 Cache/StateManager 负责）
- 审计日志（由 AuditLogger 写 JSONL 文件）

---

## 2. 数据库架构

### 2.1 单文件 SQLite 设计

```
ztrade/data/
└── decisions.db (单个 SQLite 文件, WAL 模式)
    ├── signal_traces        -- 信号溯源 (已有, 需迁移 node_id)
    ├── risk_check_traces    -- 风控检查 (已有, 需迁移 node_id)
    ├── order_intents        -- 订单意图 (已有, 需迁移 node_id)
    ├── bracket_orders       -- TP/SL 追踪 (已有, 无需改动)
    └── alert_history        -- 告警历史 (新建)
```

### 2.2 SQLite WAL 模式配置

```python
# 写连接 (TradingNode 主线程, 单实例)
class DecisionStore:
    def __init__(self, db_path: str = "data/decisions.db") -> None:
        self._db_path = db_path
        self._conn = sqlite3.connect(
            db_path,
            check_same_thread=False,
            timeout=5.0,                    # busy_timeout = 5000ms
        )
        # WAL 模式: 允许并发读写
        self._conn.execute("PRAGMA journal_mode=WAL")
        # NORMAL 同步: 平衡性能和安全 (WAL 模式下数据不丢)
        self._conn.execute("PRAGMA synchronous=NORMAL")
        # 内存映射加速读取
        self._conn.execute("PRAGMA mmap_size=67108864")   # 64MB
        # 限制 WAL 文件大小
        self._conn.execute("PRAGMA wal_autocheckpoint=1000")
        self._ensure_tables()
        self._migrate_node_id()
```

```python
# 只读连接 (WebAPI 线程池, 可创建多个)
def create_readonly_connection(db_path: str) -> sqlite3.Connection:
    """为 WebAPI 创建只读连接。

    使用 file: URI 的 mode=ro 确保只读,
    即使多个 WebAPI 线程同时读取也不会阻塞写入。
    """
    conn = sqlite3.connect(
        f"file:{db_path}?mode=ro",
        uri=True,
        timeout=5.0,
        check_same_thread=False,
    )
    conn.execute("PRAGMA query_only=ON")
    conn.row_factory = sqlite3.Row      # 支持按列名访问
    return conn
```

### 2.3 为什么选择这个配置

| 配置项 | 值 | 原因 |
|--------|-----|------|
| `journal_mode=WAL` | WAL | 允许读写并发, 读不阻塞写 |
| `synchronous=NORMAL` | NORMAL | WAL 模式下 NORMAL 不会丢数据, 比 FULL 快 |
| `timeout=5.0` (5000ms) | 5s | 写锁等待时间, 覆盖最慢情况 |
| `check_same_thread=False` | False | TradingNode 可能从回调线程写入 |
| `mode=ro` (读连接) | 只读 | WebAPI 不需要写权限, 减少锁竞争 |
| `mmap_size=64MB` | 64MB | 加速频繁读取的小表 |
| `wal_autocheckpoint=1000` | 1000 页 | 防止 WAL 文件无限增长 |

---

## 3. 表结构设计 (完整 DDL)

### 3.1 signal_traces (信号溯源)

```sql
CREATE TABLE IF NOT EXISTS signal_traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id TEXT UNIQUE NOT NULL,
    timestamp_ms INTEGER NOT NULL,
    source TEXT NOT NULL,                  -- "INTERNAL" | "EXTERNAL"
    strategy_name TEXT NOT NULL,
    symbol TEXT NOT NULL,
    direction TEXT NOT NULL,               -- "LONG" | "SHORT" | "EXIT"
    market_snapshot TEXT NOT NULL,          -- JSON: MarketSnapshot
    decision_conditions TEXT,              -- JSON: ConditionMet[]
    strategy_params TEXT,                  -- JSON: 参数快照
    reason_text TEXT,
    node_id TEXT NOT NULL DEFAULT 'unknown',  -- 迁移新增
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 索引策略
CREATE INDEX IF NOT EXISTS idx_signal_traces_time ON signal_traces(timestamp_ms DESC);
CREATE INDEX IF NOT EXISTS idx_signal_traces_symbol ON signal_traces(symbol);
CREATE INDEX IF NOT EXISTS idx_signal_traces_strategy ON signal_traces(strategy_name);
CREATE INDEX IF NOT EXISTS idx_signal_traces_node ON signal_traces(node_id);
-- 复合索引: 支持 DecisionLab 按 node_id + 时间范围查询
CREATE INDEX IF NOT EXISTS idx_signal_traces_node_time ON signal_traces(node_id, timestamp_ms DESC);
```

### 3.2 risk_check_traces (风控检查明细)

```sql
CREATE TABLE IF NOT EXISTS risk_check_traces (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id TEXT NOT NULL UNIQUE,          -- 关联 signal_traces.trace_id (1:1)
    final_decision TEXT NOT NULL,           -- "APPROVED" | "DENIED" | "REDUCED"
    final_quantity TEXT NOT NULL,
    original_quantity TEXT NOT NULL,
    rule_checks TEXT NOT NULL,              -- JSON: RuleCheckDetail[]
    reject_reason TEXT,
    triggered_rules TEXT,                   -- JSON: ["R1", "R3"]
    risk_snapshot TEXT,                     -- JSON: 风险指标快照
    suggestions TEXT,
    check_start_ms INTEGER NOT NULL,
    check_end_ms INTEGER NOT NULL,
    node_id TEXT NOT NULL DEFAULT 'unknown',  -- 迁移新增
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (trace_id) REFERENCES signal_traces(trace_id)
);

CREATE INDEX IF NOT EXISTS idx_risk_traces_time ON risk_check_traces(check_start_ms DESC);
CREATE INDEX IF NOT EXISTS idx_risk_traces_decision ON risk_check_traces(final_decision);
CREATE INDEX IF NOT EXISTS idx_risk_traces_node ON risk_check_traces(node_id);
```

### 3.3 order_intents (订单意图)

```sql
CREATE TABLE IF NOT EXISTS order_intents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    intent_id TEXT UNIQUE NOT NULL,
    signal_id TEXT NOT NULL,               -- 关联 signal_traces.trace_id
    trace_id TEXT,                          -- 冗余字段, v2 迁移时删除
    exchange TEXT NOT NULL,
    symbol TEXT NOT NULL,
    direction TEXT NOT NULL,
    action TEXT NOT NULL,                   -- "OPEN" | "CLOSE"
    requested_qty TEXT NOT NULL,
    approved_qty TEXT NOT NULL,
    filled_qty TEXT DEFAULT '0',
    entry_price TEXT,
    stop_loss TEXT,
    take_profit TEXT,
    status TEXT NOT NULL,                   -- IntentStatus 枚举值
    status_history TEXT,                    -- JSON: StatusTransition[]
    parent_order_id TEXT,
    tp_order_id TEXT,
    sl_order_id TEXT,
    created_at_ms INTEGER NOT NULL,
    updated_at_ms INTEGER NOT NULL,
    node_id TEXT NOT NULL DEFAULT 'unknown',  -- 迁移新增
    FOREIGN KEY (signal_id) REFERENCES signal_traces(trace_id)
);

CREATE INDEX IF NOT EXISTS idx_intents_signal ON order_intents(signal_id);
CREATE INDEX IF NOT EXISTS idx_intents_status ON order_intents(status);
CREATE INDEX IF NOT EXISTS idx_intents_symbol ON order_intents(symbol);
CREATE INDEX IF NOT EXISTS idx_intents_time ON order_intents(created_at_ms DESC);
CREATE INDEX IF NOT EXISTS idx_intents_node ON order_intents(node_id);
-- 复合索引: 活跃意图查询
CREATE INDEX IF NOT EXISTS idx_intents_node_status ON order_intents(node_id, status);
```

### 3.4 bracket_orders (TP/SL 追踪, 已有)

```sql
-- 已在 decision_store.py:144-160 实现, 无需改动
CREATE TABLE IF NOT EXISTS bracket_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    parent_order_id TEXT UNIQUE NOT NULL,
    tp_order_id TEXT,
    sl_order_id TEXT,
    tp_price TEXT,
    sl_price TEXT,
    tp_status TEXT,
    sl_status TEXT,
    triggered_order TEXT,                  -- "TP" | "SL" | NULL
    trigger_snapshot TEXT,                 -- JSON
    current_distance_tp_pct REAL,
    current_distance_sl_pct REAL,
    updated_at_ms INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_bracket_orders_parent ON bracket_orders(parent_order_id);
```

### 3.5 alert_history (告警历史, 新建)

```sql
CREATE TABLE IF NOT EXISTS alert_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id TEXT UNIQUE NOT NULL,
    timestamp_ms INTEGER NOT NULL,
    node_id TEXT NOT NULL,
    type TEXT NOT NULL,                    -- AlertType 枚举值
    severity TEXT NOT NULL,                -- AlertSeverity 枚举值
    message TEXT NOT NULL,
    status TEXT DEFAULT 'active',          -- AlertStatus 枚举值
    created_at_ms INTEGER DEFAULT (cast((julianday('now') - 2440587.5) * 86400000 as integer))
);

CREATE INDEX IF NOT EXISTS idx_alert_time ON alert_history(timestamp_ms DESC);
CREATE INDEX IF NOT EXISTS idx_alert_node ON alert_history(node_id);
CREATE INDEX IF NOT EXISTS idx_alert_status ON alert_history(status);
-- 复合索引: 告警列表查询 (按 node_id + status + 时间)
CREATE INDEX IF NOT EXISTS idx_alert_node_status ON alert_history(node_id, status, timestamp_ms DESC);
```

**alert_history 设计说明**:
- `context` 和 `suggested_action` **不持久化**, 由 Alert Publisher 推送时实时生成
- 前端刷新页面后从 `GET /alerts` 拉取历史, 可根据 `type` 在前端重新生成提示文案
- 7 个业务字段 (不含系统字段 id, created_at_ms)

---

## 4. node_id 列迁移

### 4.1 迁移策略

SQLite 的 `ALTER TABLE ... ADD COLUMN` 支持带 DEFAULT 值的新列, 不需要重建表。

```python
def _migrate_node_id(self) -> None:
    """一次性迁移: 为三表添加 node_id 列。

    幂等设计: 多次调用安全, 列已存在时跳过。
    """
    tables = ["signal_traces", "risk_check_traces", "order_intents"]

    for table in tables:
        # 检查列是否已存在
        cursor = self._conn.execute(f"PRAGMA table_info({table})")
        columns = {row[1] for row in cursor.fetchall()}

        if "node_id" not in columns:
            self._conn.execute(
                f"ALTER TABLE {table} ADD COLUMN node_id TEXT NOT NULL DEFAULT 'unknown'"
            )
            # 为新列创建索引
            self._conn.execute(
                f"CREATE INDEX IF NOT EXISTS idx_{table}_node ON {table}(node_id)"
            )
            logger.info("Migrated %s: added node_id column", table)

    self._conn.commit()
```

### 4.2 迁移后已有数据处理

- 已有记录的 `node_id` = `'unknown'`
- 新写入的记录由调用方传入正确的 `node_id`
- WebAPI 查询时如果 `node_id='unknown'` 仍可返回 (向后兼容)
- 无需批量更新历史数据 (v1 之前的数据量小, 不影响查询)

---

## 5. 写入时序 (决策链路完整流程)

### 5.1 Signal -> Risk -> Order 三阶段写入

```
CandleEvent 到达
  │
  ▼
SignalEngine.on_candle()
  │
  ├─ 策略生成信号
  │
  ├─ [阶段1] DecisionStore.save_signal_trace(SignalTrace)  ◄── 写入 signal_traces
  │   含: trace_id, strategy_name, symbol, direction, market_snapshot, node_id
  │
  ▼
RiskEngine.evaluate(signal)
  │
  ├─ R0 预检 → R1-R8 规则链
  │
  ├─ [阶段2] DecisionStore.save_risk_check_trace(RiskCheckTrace)  ◄── 写入 risk_check_traces
  │   含: trace_id(同signal), final_decision, rule_checks[], node_id
  │
  ├─ if DENIED → 链路结束
  │
  ▼
ExecutionEngine.execute(approved_signal)
  │
  ├─ [阶段3a] DecisionStore.save_order_intent(OrderIntent)  ◄── 写入 order_intents (SUBMITTING)
  │   含: intent_id, signal_id, exchange, symbol, qty, node_id
  │
  ├─ 提交到交易所
  │
  ├─ [阶段3b] DecisionStore.save_order_intent(intent)  ◄── 更新 order_intents (FILLED/REJECTED)
  │
  ▼
ProtectionEngine.register_protection()
  │
  └─ [阶段4] DecisionStore.save_bracket_status(BracketOrderStatus)  ◄── 写入 bracket_orders
      含: parent_order_id, tp/sl_price, tp/sl_order_id
```

### 5.2 写入约束

| 约束 | 说明 | 实现方式 |
|------|------|---------|
| **单写者** | 所有写操作来自 TradingNode 主线程 | 架构保证, 无需锁 |
| **trace_id 唯一** | signal_traces.trace_id UNIQUE | SQLite UNIQUE 约束 |
| **1:1 关联** | risk_check_traces.trace_id → signal_traces.trace_id | FOREIGN KEY |
| **幂等写入** | `INSERT OR REPLACE` 保证重复写入安全 | SQLite upsert |
| **事务边界** | 每次 save 独立 commit | 每次写单条, commit 延迟低 |

### 5.3 alert_history 写入 (独立于决策链路)

```
告警事件触发 (data_stale / risk_trigger / node_degraded / order_failed)
  │
  ├─ AlertPublisher.publish(alert_data)
  │   ├─ 写入 alert_history 表
  │   └─ Redis PUBLISH pub:{node_id}:alert
  │
  ▼
WebAPI Redis→WS bridge 转发到前端
```

---

## 6. 并发读写模型

### 6.1 并发架构图

```
┌──────────────┐          ┌─────────────────────────────┐
│ TradingNode  │          │         decisions.db         │
│  (主线程)     │─────────▶│  WAL Mode                   │
│              │  写连接    │  ┌───────┐  ┌────────────┐  │
│  save_signal │  (单个)   │  │ DB    │  │ WAL File   │  │
│  save_risk   │──────────▶│  │ File  │  │ (写追加)    │  │
│  save_intent │          │  └───────┘  └────────────┘  │
└──────────────┘          │       ▲            ▲        │
                          │       │            │        │
┌──────────────┐          │  ┌────┴────────────┴─────┐  │
│ WebAPI       │          │  │   读取时合并 DB+WAL    │  │
│  (线程池)    │──────────▶│  └──────────────────────┘  │
│              │  只读连接  │                            │
│  GET /traces │  (多个)   │                            │
│  GET /stats  │          │                            │
│  GET /full   │          │                            │
└──────────────┘          └─────────────────────────────┘
```

### 6.2 WAL 模式并发原理

1. **写操作**: 追加到 WAL 文件 (不修改主 DB 文件)
2. **读操作**: 同时读取主 DB + WAL, 合并得到最新状态
3. **checkpoint**: 定期将 WAL 合并回主 DB (autocheckpoint=1000)
4. **关键**: 读不阻塞写, 写不阻塞读 (WAL 模式独有优势)

### 6.3 连接管理

```python
class DecisionStoreManager:
    """管理 DecisionStore 的写连接和只读连接池。

    使用模式:
    - 写连接: TradingNode 启动时创建一个 DecisionStore 实例
    - 读连接: WebAPI 启动时创建 readonly 连接池
    """

    def __init__(self, db_path: str = "data/decisions.db") -> None:
        self._db_path = db_path
        self._writer: Optional[DecisionStore] = None
        self._reader_pool: list[sqlite3.Connection] = []
        self._pool_size = 3        # 只读连接数
        self._pool_lock = threading.Lock()

    def get_writer(self) -> DecisionStore:
        """获取写连接 (单例)。"""
        if self._writer is None:
            self._writer = DecisionStore(self._db_path)
        return self._writer

    def get_reader(self) -> sqlite3.Connection:
        """从连接池获取只读连接。

        线程安全: 用 Lock 保护 pool 的 pop/append。
        如果池空, 创建新连接 (不阻塞)。
        """
        with self._pool_lock:
            if self._reader_pool:
                return self._reader_pool.pop()
        return create_readonly_connection(self._db_path)

    def return_reader(self, conn: sqlite3.Connection) -> None:
        """归还只读连接到池。"""
        with self._pool_lock:
            if len(self._reader_pool) < self._pool_size:
                self._reader_pool.append(conn)
            else:
                conn.close()

    def close_all(self) -> None:
        """关闭所有连接。"""
        if self._writer:
            self._writer.close()
        for conn in self._reader_pool:
            conn.close()
        self._reader_pool.clear()
```

### 6.4 WebAPI 只读查询示例

```python
# webapi/routes/decisions.py 中使用只读连接

def list_signal_traces_readonly(
    store_manager: DecisionStoreManager,
    node_id: Optional[str] = None,
    start_ms: Optional[int] = None,
    end_ms: Optional[int] = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict]:
    """使用只读连接查询信号列表。"""
    conn = store_manager.get_reader()
    try:
        conditions = []
        params = []

        if node_id:
            conditions.append("s.node_id = ?")
            params.append(node_id)
        if start_ms:
            conditions.append("s.timestamp_ms >= ?")
            params.append(start_ms)
        if end_ms:
            conditions.append("s.timestamp_ms <= ?")
            params.append(end_ms)

        where = "WHERE " + " AND ".join(conditions) if conditions else ""

        cursor = conn.execute(
            f"""SELECT s.trace_id, s.timestamp_ms, s.symbol, s.strategy_name,
                       s.direction, s.source, s.node_id,
                       r.final_decision,
                       o.status AS intent_status
                FROM signal_traces s
                LEFT JOIN risk_check_traces r ON s.trace_id = r.trace_id
                LEFT JOIN order_intents o ON s.trace_id = o.signal_id
                {where}
                ORDER BY s.timestamp_ms DESC
                LIMIT ? OFFSET ?""",
            (*params, limit, offset),
        )
        return [dict(row) for row in cursor]
    finally:
        store_manager.return_reader(conn)
```

---

## 7. 三表 JOIN 查询 (DecisionLab 完整链路)

### 7.1 完整决策链路 JOIN

DecisionLab 页面需要展示 Signal -> Risk -> Order 的完整链路。核心 JOIN 查询:

```sql
-- 获取完整决策链路列表 (DecisionLab 主视图)
SELECT
    s.trace_id,
    s.timestamp_ms,
    s.symbol,
    s.strategy_name,
    s.direction,
    s.source,
    s.node_id,
    s.reason_text,
    -- 风控结果
    r.final_decision,
    r.reject_reason,
    r.triggered_rules,
    r.check_end_ms - r.check_start_ms AS risk_check_duration_ms,
    -- 订单结果
    o.intent_id,
    o.status AS intent_status,
    o.filled_qty,
    o.entry_price,
    o.parent_order_id,
    -- TP/SL 状态
    b.tp_price,
    b.sl_price,
    b.tp_status,
    b.sl_status,
    b.current_distance_tp_pct,
    b.current_distance_sl_pct
FROM signal_traces s
LEFT JOIN risk_check_traces r ON s.trace_id = r.trace_id
LEFT JOIN order_intents o ON s.trace_id = o.signal_id
LEFT JOIN bracket_orders b ON o.parent_order_id = b.parent_order_id
WHERE s.node_id = ?
  AND s.timestamp_ms BETWEEN ? AND ?
ORDER BY s.timestamp_ms DESC
LIMIT ? OFFSET ?;
```

### 7.2 风控拦截明细 (按规则过滤)

```sql
-- 查询被拦截的信号 (DENIED 或 REDUCED)
SELECT
    r.trace_id,
    r.final_decision,
    r.reject_reason,
    r.triggered_rules,
    r.final_quantity,
    r.original_quantity,
    r.check_start_ms,
    s.symbol,
    s.strategy_name,
    s.direction,
    s.node_id
FROM risk_check_traces r
JOIN signal_traces s ON r.trace_id = s.trace_id
WHERE r.node_id = ?
  AND r.final_decision IN ('DENIED', 'REDUCED')
  AND r.check_start_ms BETWEEN ? AND ?
ORDER BY r.check_start_ms DESC
LIMIT ?;
```

### 7.3 统计时间线 (按小时/天聚合)

```sql
-- 按小时聚合信号统计 (granularity = 'hour')
SELECT
    (s.timestamp_ms / 3600000) * 3600000 AS bucket_ms,
    COUNT(*) AS total_signals,
    SUM(CASE WHEN r.final_decision = 'APPROVED' THEN 1 ELSE 0 END) AS approved,
    SUM(CASE WHEN r.final_decision = 'DENIED' THEN 1 ELSE 0 END) AS denied,
    SUM(CASE WHEN r.final_decision = 'REDUCED' THEN 1 ELSE 0 END) AS reduced
FROM signal_traces s
LEFT JOIN risk_check_traces r ON s.trace_id = r.trace_id
WHERE s.node_id = ?
  AND s.timestamp_ms BETWEEN ? AND ?
GROUP BY bucket_ms
ORDER BY bucket_ms;
```

### 7.4 按策略统计

```sql
-- 按策略聚合 (GET /api/v1/decisions/stats/by-strategy)
SELECT
    s.strategy_name,
    COUNT(*) AS total_signals,
    SUM(CASE WHEN r.final_decision = 'APPROVED' THEN 1 ELSE 0 END) AS approved,
    SUM(CASE WHEN r.final_decision = 'DENIED' THEN 1 ELSE 0 END) AS denied,
    SUM(CASE WHEN o.status = 'FILLED' THEN 1 ELSE 0 END) AS filled,
    AVG(CAST(o.filled_qty AS REAL)) AS avg_filled_qty
FROM signal_traces s
LEFT JOIN risk_check_traces r ON s.trace_id = r.trace_id
LEFT JOIN order_intents o ON s.trace_id = o.signal_id
WHERE s.node_id = ?
  AND s.timestamp_ms BETWEEN ? AND ?
GROUP BY s.strategy_name;
```

---

## 8. 索引策略

### 8.1 索引设计原则

| 原则 | 说明 |
|------|------|
| **覆盖高频查询** | 每个 WHERE 条件组合都有对应索引 |
| **复合索引优先** | (node_id, timestamp_ms) 覆盖最常见的 "按节点+时间" 查询 |
| **避免过度索引** | 每表最多 4-5 个索引, 避免写入放大 |
| **DESC 排序** | 时间索引 DESC, 匹配 `ORDER BY timestamp_ms DESC` |

### 8.2 完整索引清单

| 表 | 索引名 | 列 | 用途 |
|----|--------|-----|------|
| signal_traces | idx_signal_traces_time | timestamp_ms DESC | 时间范围查询 |
| signal_traces | idx_signal_traces_symbol | symbol | 品种过滤 |
| signal_traces | idx_signal_traces_strategy | strategy_name | 策略过滤 |
| signal_traces | idx_signal_traces_node | node_id | 节点过滤 |
| signal_traces | idx_signal_traces_node_time | (node_id, timestamp_ms DESC) | **核心**: 节点+时间范围 |
| risk_check_traces | idx_risk_traces_time | check_start_ms DESC | 时间范围查询 |
| risk_check_traces | idx_risk_traces_decision | final_decision | 决策类型过滤 |
| risk_check_traces | idx_risk_traces_node | node_id | 节点过滤 |
| order_intents | idx_intents_signal | signal_id | JOIN 查询 |
| order_intents | idx_intents_status | status | 活跃意图查询 |
| order_intents | idx_intents_symbol | symbol | 品种过滤 |
| order_intents | idx_intents_time | created_at_ms DESC | 时间排序 |
| order_intents | idx_intents_node | node_id | 节点过滤 |
| order_intents | idx_intents_node_status | (node_id, status) | **核心**: 节点+状态过滤 |
| bracket_orders | idx_bracket_orders_parent | parent_order_id | PK lookup |
| alert_history | idx_alert_time | timestamp_ms DESC | 时间范围查询 |
| alert_history | idx_alert_node | node_id | 节点过滤 |
| alert_history | idx_alert_status | status | 状态过滤 |
| alert_history | idx_alert_node_status | (node_id, status, timestamp_ms DESC) | **核心**: 告警列表 |

### 8.3 索引如何加速 JOIN 查询

```
signal_traces s LEFT JOIN risk_check_traces r ON s.trace_id = r.trace_id
                                                  ^^^^^^^^^^
                            risk_check_traces.trace_id 是 UNIQUE 约束 → 自动有索引

signal_traces s LEFT JOIN order_intents o ON s.trace_id = o.signal_id
                                             ^^^^^^^^^^
                            idx_intents_signal 索引覆盖

order_intents o LEFT JOIN bracket_orders b ON o.parent_order_id = b.parent_order_id
                                              ^^^^^^^^^^^^^^^^^
                            bracket_orders.parent_order_id 是 UNIQUE 约束 → 自动有索引
```

---

## 9. 代码改造要点

### 9.1 DecisionStore.__init__ 改造

当前代码 (`decision_store.py:66-72`):

```python
# 当前
def __init__(self, db_path: str = "data/decisions.db") -> None:
    self._db_path = db_path
    self._conn = sqlite3.connect(db_path, check_same_thread=False)
    self._conn.execute("PRAGMA journal_mode=WAL")
    self._conn.execute("PRAGMA synchronous=NORMAL")
    self._ensure_tables()
```

改造后:

```python
def __init__(self, db_path: str = "data/decisions.db", node_id: str = "unknown") -> None:
    self._db_path = db_path
    self._node_id = node_id
    self._conn = sqlite3.connect(
        db_path,
        check_same_thread=False,
        timeout=5.0,                              # 新增: busy_timeout
    )
    self._conn.execute("PRAGMA journal_mode=WAL")
    self._conn.execute("PRAGMA synchronous=NORMAL")
    self._conn.execute("PRAGMA mmap_size=67108864")    # 新增: 64MB mmap
    self._conn.execute("PRAGMA wal_autocheckpoint=1000")  # 新增
    self._ensure_tables()
    self._migrate_node_id()                        # 新增: node_id 迁移
    logger.info("DecisionStore initialized at %s (node=%s)", db_path, node_id)
```

### 9.2 save 方法改造 (传入 node_id)

所有 save 方法需要在写入时包含 `node_id`:

```python
def save_signal_trace(self, trace: SignalTrace, node_id: Optional[str] = None) -> bool:
    """保存信号溯源记录。"""
    nid = node_id or self._node_id
    try:
        self._conn.execute(
            """INSERT OR REPLACE INTO signal_traces
               (trace_id, timestamp_ms, source, strategy_name, symbol, direction,
                market_snapshot, decision_conditions, strategy_params, reason_text, node_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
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
                nid,
            ),
        )
        self._conn.commit()
        return True
    except Exception as e:
        logger.error("Failed to save SignalTrace: %s", e)
        return False
```

同样的模式应用于 `save_risk_check_trace` 和 `save_order_intent`。

### 9.3 alert_history 表创建 (新增到 _ensure_tables)

```python
def _ensure_tables(self) -> None:
    # ... 已有的 signal_traces, risk_check_traces, order_intents, bracket_orders ...

    # 新增: alert_history 表
    self._conn.execute("""
        CREATE TABLE IF NOT EXISTS alert_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            alert_id TEXT UNIQUE NOT NULL,
            timestamp_ms INTEGER NOT NULL,
            node_id TEXT NOT NULL,
            type TEXT NOT NULL,
            severity TEXT NOT NULL,
            message TEXT NOT NULL,
            status TEXT DEFAULT 'active',
            created_at_ms INTEGER DEFAULT (cast((julianday('now') - 2440587.5) * 86400000 as integer))
        )
    """)

    # 新增: alert_history 索引
    self._conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_alert_time ON alert_history(timestamp_ms DESC)
    """)
    self._conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_alert_node ON alert_history(node_id)
    """)
    self._conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_alert_status ON alert_history(status)
    """)
    self._conn.execute("""
        CREATE INDEX IF NOT EXISTS idx_alert_node_status
        ON alert_history(node_id, status, timestamp_ms DESC)
    """)

    # ... 已有的复合索引 ...
    self._conn.commit()
```

### 9.4 AlertStore 方法 (新增)

```python
# alert_history 操作

def save_alert(self, alert_id: str, timestamp_ms: int, node_id: str,
               alert_type: str, severity: str, message: str) -> bool:
    """保存告警记录。"""
    try:
        self._conn.execute(
            """INSERT OR IGNORE INTO alert_history
               (alert_id, timestamp_ms, node_id, type, severity, message)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (alert_id, timestamp_ms, node_id, alert_type, severity, message),
        )
        self._conn.commit()
        return True
    except Exception as e:
        logger.error("Failed to save alert: %s", e)
        return False

def update_alert_status(self, alert_id: str, status: str) -> bool:
    """更新告警状态 (acknowledged / dismissed)。"""
    try:
        self._conn.execute(
            "UPDATE alert_history SET status = ? WHERE alert_id = ?",
            (status, alert_id),
        )
        self._conn.commit()
        return True
    except Exception as e:
        logger.error("Failed to update alert status: %s", e)
        return False

def list_alerts(
    self,
    node_id: Optional[str] = None,
    alert_type: Optional[str] = None,
    severity: Optional[str] = None,
    status: Optional[str] = None,
    start_ms: Optional[int] = None,
    end_ms: Optional[int] = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict]:
    """查询告警列表。"""
    conditions = []
    params = []

    if node_id:
        conditions.append("node_id = ?")
        params.append(node_id)
    if alert_type:
        conditions.append("type = ?")
        params.append(alert_type)
    if severity:
        conditions.append("severity = ?")
        params.append(severity)
    if status:
        conditions.append("status = ?")
        params.append(status)
    if start_ms:
        conditions.append("timestamp_ms >= ?")
        params.append(start_ms)
    if end_ms:
        conditions.append("timestamp_ms <= ?")
        params.append(end_ms)

    where = "WHERE " + " AND ".join(conditions) if conditions else ""

    cursor = self._conn.execute(
        f"""SELECT alert_id, timestamp_ms, node_id, type, severity, message, status
            FROM alert_history {where}
            ORDER BY timestamp_ms DESC LIMIT ? OFFSET ?""",
        (*params, limit, offset),
    )
    return [
        {
            "alert_id": row[0],
            "timestamp_ms": row[1],
            "node_id": row[2],
            "type": row[3],
            "severity": row[4],
            "message": row[5],
            "status": row[6],
        }
        for row in cursor
    ]
```

---

## 10. 数据导出

### 10.1 CSV 导出

```python
def export_traces_csv(
    self,
    node_id: str,
    start_ms: int,
    end_ms: int,
    output_path: str,
) -> int:
    """导出决策链路为 CSV 文件。返回导出行数。"""
    import csv

    cursor = self._conn.execute(
        """SELECT s.trace_id, s.timestamp_ms, s.symbol, s.strategy_name,
                  s.direction, s.source, s.node_id,
                  r.final_decision, r.reject_reason, r.triggered_rules,
                  o.intent_id, o.status, o.filled_qty, o.entry_price
           FROM signal_traces s
           LEFT JOIN risk_check_traces r ON s.trace_id = r.trace_id
           LEFT JOIN order_intents o ON s.trace_id = o.signal_id
           WHERE s.node_id = ? AND s.timestamp_ms BETWEEN ? AND ?
           ORDER BY s.timestamp_ms DESC""",
        (node_id, start_ms, end_ms),
    )

    headers = [
        "trace_id", "timestamp_ms", "symbol", "strategy_name",
        "direction", "source", "node_id",
        "risk_decision", "reject_reason", "triggered_rules",
        "intent_id", "intent_status", "filled_qty", "entry_price",
    ]

    count = 0
    with open(output_path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        for row in cursor:
            writer.writerow(row)
            count += 1

    return count
```

### 10.2 JSON 导出

```python
def export_traces_json(
    self,
    node_id: str,
    start_ms: int,
    end_ms: int,
    output_path: str,
) -> int:
    """导出决策链路为 JSON 文件 (JSONL 格式)。返回导出行数。"""
    import json

    cursor = self._conn.execute(
        """SELECT s.trace_id, s.timestamp_ms, s.symbol, s.strategy_name,
                  s.direction, s.source, s.node_id, s.market_snapshot,
                  r.final_decision, r.rule_checks, r.triggered_rules,
                  o.intent_id, o.status, o.filled_qty, o.entry_price
           FROM signal_traces s
           LEFT JOIN risk_check_traces r ON s.trace_id = r.trace_id
           LEFT JOIN order_intents o ON s.trace_id = o.signal_id
           WHERE s.node_id = ? AND s.timestamp_ms BETWEEN ? AND ?
           ORDER BY s.timestamp_ms DESC""",
        (node_id, start_ms, end_ms),
    )

    count = 0
    with open(output_path, "w") as f:
        for row in cursor:
            record = {
                "trace_id": row[0],
                "timestamp_ms": row[1],
                "symbol": row[2],
                "strategy_name": row[3],
                "direction": row[4],
                "source": row[5],
                "node_id": row[6],
                "market_snapshot": json.loads(row[7]) if row[7] else None,
                "risk_decision": row[8],
                "rule_checks": json.loads(row[9]) if row[9] else None,
                "triggered_rules": json.loads(row[10]) if row[10] else None,
                "intent_id": row[11],
                "intent_status": row[12],
                "filled_qty": row[13],
                "entry_price": row[14],
            }
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
            count += 1

    return count
```

---

## 11. 备份策略

### 11.1 在线备份 (推荐)

SQLite WAL 模式支持在线备份, 不阻塞读写:

```python
def backup_database(self, backup_path: str) -> None:
    """在线备份数据库。

    使用 SQLite 的 backup API, 不阻塞并发读写。
    建议每日定时执行。
    """
    backup_conn = sqlite3.connect(backup_path)
    try:
        self._conn.backup(backup_conn, pages=100, sleep=0.01)
        logger.info("Database backed up to %s", backup_path)
    finally:
        backup_conn.close()
```

### 11.2 备份计划

| 项目 | 策略 | 保留 |
|------|------|------|
| **每日备份** | 每天 00:00 UTC 执行 `backup_database()` | 保留 30 天 |
| **备份路径** | `data/backups/decisions_{date}.db` | 自动清理 |
| **数据量预估** | 每天 ~1000 条信号 x 3 表 = ~3000 行 | ~10MB/月 |
| **恢复方式** | 直接 `cp backup.db decisions.db` | 重启即可 |

### 11.3 数据清理

```python
def cleanup_old_records(self, retention_days: int = 90) -> dict[str, int]:
    """清理超过保留期的旧记录。

    返回各表删除的行数。
    """
    cutoff_ms = int((time.time() - retention_days * 86400) * 1000)
    deleted = {}

    for table, time_col in [
        ("signal_traces", "timestamp_ms"),
        ("risk_check_traces", "check_start_ms"),
        ("order_intents", "created_at_ms"),
        ("alert_history", "timestamp_ms"),
    ]:
        cursor = self._conn.execute(
            f"DELETE FROM {table} WHERE {time_col} < ?",
            (cutoff_ms,),
        )
        deleted[table] = cursor.rowcount

    # bracket_orders 通过 order_intents 关联清理
    cursor = self._conn.execute(
        """DELETE FROM bracket_orders
           WHERE parent_order_id NOT IN (SELECT parent_order_id FROM order_intents WHERE parent_order_id IS NOT NULL)"""
    )
    deleted["bracket_orders"] = cursor.rowcount

    self._conn.commit()
    logger.info("Cleanup completed: %s", deleted)
    return deleted
```

---

## 12. 性能基准

### 12.1 目标性能指标

| 指标 | 目标值 | 说明 |
|------|--------|------|
| **写入吞吐** | >= 50 writes/s | TradingNode 决策链路写入 |
| **读取吞吐** | >= 1000 reads/s | WebAPI 并发查询 |
| **单次写入延迟** | < 5ms (P95) | 不阻塞交易主循环 |
| **单次读取延迟** | < 10ms (P95) | HTTP 响应时间要求 |
| **JOIN 查询延迟** | < 50ms (P95) | 三表 JOIN + LIMIT 100 |
| **数据量** | 支持 100 万行/表 | 约 3 年数据 |

### 12.2 预期实际性能 (SQLite WAL)

基于 SQLite WAL 模式的已知基准:

| 操作 | 预期性能 | 依据 |
|------|---------|------|
| INSERT (单条) | ~2000/s | WAL 模式, NORMAL sync |
| SELECT (索引) | ~50000/s | 内存映射, B-tree 索引 |
| SELECT (JOIN) | ~5000/s | 三表 JOIN, 覆盖索引 |
| 并发读 | 线性扩展 | WAL 读不阻塞写 |

实际场景远低于 SQLite 极限:
- 写入: 每个 K线 周期最多 ~10 条写入 (远低于 50 writes/s 限制)
- 读取: 前端轮询 + 页面操作, 峰值不超过 100 reads/s

### 12.3 压力测试方案

```python
def benchmark_concurrent_rw(db_path: str, duration_s: int = 10) -> dict:
    """并发读写压力测试。

    启动 1 个写线程 + 4 个读线程, 运行 duration_s 秒。
    验证: 写入成功率 100%, 读取无 "database is locked" 错误。
    """
    import threading
    import time

    store = DecisionStore(db_path)
    errors = {"write": 0, "read": 0}
    counts = {"write": 0, "read": 0}
    stop = threading.Event()

    def writer():
        while not stop.is_set():
            trace = SignalTrace(
                trace_id=f"bench-{uuid.uuid4().hex[:8]}",
                timestamp_ms=int(time.time() * 1000),
                source="INTERNAL",
                strategy_name="bench_strategy",
                symbol="BTCUSDT",
                direction="LONG",
                market_snapshot=MarketSnapshot(
                    timestamp_ms=int(time.time() * 1000),
                    symbol="BTCUSDT",
                    current_price=Decimal("42000"),
                    bid_price=Decimal("41999"),
                    ask_price=Decimal("42001"),
                ),
            )
            if store.save_signal_trace(trace):
                counts["write"] += 1
            else:
                errors["write"] += 1

    def reader():
        conn = create_readonly_connection(db_path)
        while not stop.is_set():
            try:
                conn.execute(
                    "SELECT * FROM signal_traces ORDER BY timestamp_ms DESC LIMIT 100"
                ).fetchall()
                counts["read"] += 1
            except Exception:
                errors["read"] += 1
        conn.close()

    # 启动线程
    threads = [threading.Thread(target=writer)]
    threads += [threading.Thread(target=reader) for _ in range(4)]
    for t in threads:
        t.start()

    time.sleep(duration_s)
    stop.set()

    for t in threads:
        t.join()

    store.close()
    return {
        "duration_s": duration_s,
        "writes": counts["write"],
        "reads": counts["read"],
        "write_errors": errors["write"],
        "read_errors": errors["read"],
        "writes_per_s": counts["write"] / duration_s,
        "reads_per_s": counts["read"] / duration_s,
    }
```

---

## 13. 改动文件清单

### 步骤 1: 修改 DecisionStore (核心改动)

| 文件 | 操作 | 改动点 |
|------|------|--------|
| `ztrade/infra/decision_store.py` | **修改** | __init__ 加 node_id + busy_timeout + mmap; _ensure_tables 加 alert_history; _migrate_node_id; save 方法加 node_id 参数; 新增 alert CRUD; 新增 export/backup/cleanup |

### 步骤 2: WebAPI 只读连接 (新增)

| 文件 | 操作 | 改动点 |
|------|------|--------|
| `ztrade/infra/decision_store.py` | **在同文件末尾新增** | `create_readonly_connection()` 函数 + `DecisionStoreManager` 类 |

### 步骤 3: WebAPI 路由改造

| 文件 | 操作 | 改动点 |
|------|------|--------|
| `ztrade/webapi/routes/decisions.py` | **修改** | list_signal_traces 加 node_id 过滤; list_risk_interceptions 加 node_id 过滤; 新增 stats/timeline 和 stats/by-strategy 端点 |

---

## 14. 与其他模块的接口约定

### 14.1 写入端 (上游模块调用 DecisionStore)

| 调用方 | 调用方法 | 时机 |
|--------|---------|------|
| M03 SignalEngine | `store.save_signal_trace(trace, node_id=...)` | 信号生成后 |
| M04 RiskEngine | `store.save_risk_check_trace(trace, node_id=...)` | 风控检查完成后 |
| M05 ExecutionEngine | `store.save_order_intent(intent, node_id=...)` | 订单提交前/状态更新后 |
| M06 ProtectionEngine | `store.save_bracket_status(status)` | TP/SL 注册/更新后 |
| M02 AlertPublisher | `store.save_alert(...)` | 告警产生时 |

### 14.2 读取端 (下游模块查询 DecisionStore)

| 调用方 | 查询方法 | 用途 |
|--------|---------|------|
| M09 WebAPI | `store.get_full_trace(signal_id)` | GET /decisions/traces/{id}/full |
| M09 WebAPI | `store.list_signal_traces(node_id=...)` | GET /decisions/traces?node_id= |
| M09 WebAPI | `store.list_alerts(node_id=...)` | GET /alerts?node_id= |
| M09 WebAPI | `store.get_risk_stats(...)` | GET /decisions/risk/stats |
| M09 WebAPI | 只读连接 JOIN 查询 | DecisionLab 完整链路 |

---

## 15. 验证清单

### 15.1 功能验证

- [ ] `_migrate_node_id()` 幂等: 多次调用不报错, 列只添加一次
- [ ] `save_signal_trace(trace, node_id="binance_live")` 写入 node_id 字段
- [ ] `save_risk_check_trace(trace, node_id="binance_live")` 写入 node_id 字段
- [ ] `save_order_intent(intent, node_id="binance_live")` 写入 node_id 字段
- [ ] `get_full_trace(signal_id)` 返回完整四表 JOIN 结果
- [ ] alert_history 表创建成功, CRUD 正常
- [ ] `list_alerts(node_id="binance_live", status="active")` 返回正确结果
- [ ] `update_alert_status(alert_id, "acknowledged")` 更新成功
- [ ] 三表 JOIN 查询 (带 node_id 过滤) 返回正确结果
- [ ] 时间线聚合查询 (按小时) 返回正确 bucket
- [ ] CSV 导出包含三表 JOIN 数据
- [ ] JSON 导出为合法 JSONL 格式
- [ ] 数据清理删除 90 天前的记录

### 15.2 并发安全验证

- [ ] WAL 模式启用: `PRAGMA journal_mode` 返回 "wal"
- [ ] 写连接 busy_timeout = 5000ms: 写锁等待不会立即失败
- [ ] 只读连接 `mode=ro`: 执行 INSERT 返回错误
- [ ] **并发测试**: 1 写线程 + 4 读线程, 10 秒无 "database is locked" 错误
- [ ] **写入吞吐**: >= 50 writes/s (单条 INSERT + COMMIT)
- [ ] **读取吞吐**: >= 1000 reads/s (SELECT + 索引)
- [ ] checkpoint 不阻塞读取

### 15.3 迁移安全验证

- [ ] 空数据库: 直接创建带 node_id 列的表
- [ ] 已有数据库 (无 node_id): 正确 ALTER TABLE, 已有数据 node_id='unknown'
- [ ] 已迁移数据库: 再次启动不重复 ALTER TABLE
- [ ] 新写入数据: node_id 为传入值, 不是 'unknown'

### 15.4 性能验证

- [ ] 三表 JOIN + LIMIT 100: < 50ms
- [ ] signal_traces 10 万行时, 按 node_id + 时间范围查询: < 10ms
- [ ] alert_history 1 万行时, 按 node_id + status 查询: < 5ms
- [ ] 在线备份不阻塞读写
- [ ] 数据清理 (DELETE) 不锁表超过 1 秒
