# Z-Trade 测试与验证方案

> 系统验证工程师输出 | 基于 v7 架构 + ADR-001~018 + 跨角色讨论结论

---

## 一、测试分层体系

### 1.1 分层概览

```
┌─────────────────────────────────────────────────────────┐
│          Layer 1: 单元测试 (CI 每次提交必跑)             │
│          目标: 组件级正确性，确定性保证                    │
│          环境: 无外部依赖，纯内存                         │
│          耗时: < 60s                                      │
├─────────────────────────────────────────────────────────┤
│          Layer 2: 集成测试 (CI 每次提交必跑)             │
│          目标: 组件间协作，事件流端到端                    │
│          环境: 无 Redis (NullStateManager)                │
│          耗时: < 5min                                     │
├─────────────────────────────────────────────────────────┤
│          Layer 3: 系统测试 (发版前 / 每周)               │
│          目标: 全链路仿真，一致性回归                      │
│          环境: 需要 Redis                                 │
│          耗时: < 30min                                    │
├─────────────────────────────────────────────────────────┤
│          Layer 4: 压力 / 长期测试 (每月 / 按需)          │
│          目标: 性能基准，内存泄漏，极端场景               │
│          环境: 需要 Redis + Testnet                       │
│          耗时: 数小时~数天                                │
└─────────────────────────────────────────────────────────┘
```

### 1.2 测试依赖矩阵

| 测试层级 | Redis | 交易所 API | Parquet 数据 | 外部网络 |
|----------|-------|-----------|-------------|---------|
| Layer 1 单元测试 | 不需要 | 不需要 | 不需要 | 不需要 |
| Layer 2 集成测试 | 不需要 | 不需要 | 需要 (fixture) | 不需要 |
| Layer 3 系统测试 | 需要 | 不需要 | 需要 | 不需要 |
| Layer 4 压力测试 | 需要 | Testnet | 需要 | 需要 |

**关键设计决策：** CI 中 80%+ 的测试（Layer 1+2）在无 Redis 环境下运行，依赖 NullStateManager / NullCommandHandler（空对象模式，见 ADR-018 补充设计）。

---

## 二、Layer 1: 单元测试

### 2.1 Order 状态机全路径测试

覆盖 ADR-018 第12节 ORDER_STATE_TABLE 中的所有合法和非法转换。

```python
# tests/unit/test_order_state_machine.py

class TestOrderStateMachine:

    # --- 合法转换 ---

    def test_initialized_to_denied(self):
        """INITIALIZED + OrderDenied → DENIED"""
        order = create_order(status=OrderStatus.INITIALIZED)
        order.apply(OrderDenied(reason="risk_limit"))
        assert order.status == OrderStatus.DENIED

    def test_initialized_to_submitted(self):
        """INITIALIZED + OrderSubmitted → SUBMITTED"""

    def test_submitted_to_accepted(self):
        """SUBMITTED + OrderAccepted → ACCEPTED"""

    def test_submitted_to_rejected(self):
        """SUBMITTED + OrderRejected → REJECTED"""

    def test_accepted_to_partially_filled(self):
        """ACCEPTED + OrderFilled (qty < total) → PARTIALLY_FILLED"""

    def test_accepted_to_filled(self):
        """ACCEPTED + OrderFilled (qty = total) → FILLED"""

    def test_accepted_to_canceled(self):
        """ACCEPTED + OrderCanceled → CANCELED"""

    def test_accepted_to_expired(self):
        """ACCEPTED + OrderExpired → EXPIRED"""

    def test_accepted_to_updated(self):
        """ACCEPTED + OrderUpdated → ACCEPTED (同状态)"""

    def test_partially_filled_to_filled(self):
        """PARTIALLY_FILLED + OrderFilled (剩余全成) → FILLED"""

    def test_partially_filled_to_canceled(self):
        """PARTIALLY_FILLED + OrderCanceled → CANCELED"""

    # --- 非法转换 ---

    def test_filled_cannot_apply_submitted(self):
        """FILLED 是终态，不能再变"""
        order = create_order(status=OrderStatus.FILLED)
        with pytest.raises(InvalidStateTransition):
            order.apply(OrderSubmitted(...))

    def test_denied_cannot_apply_accepted(self):
        """DENIED 是终态"""
        order = create_order(status=OrderStatus.DENIED)
        with pytest.raises(InvalidStateTransition):
            order.apply(OrderAccepted(...))

    def test_canceled_cannot_apply_filled(self):
        """CANCELED 是终态"""
```

**覆盖目标：** 所有 (current_status, event_type) 组合，包括合法转换和非法转换。预计 20+ 用例。

### 2.2 Position 实体测试

```python
# tests/unit/test_position.py

class TestPosition:

    def test_open_long_position(self):
        """做多开仓"""
        fill = create_fill(side="BUY", qty=1.0, price=50000)
        pos = Position("BTCUSDT", fill)
        assert pos.quantity == 1.0
        assert pos.side == "LONG"
        assert pos.avg_entry_price == 50000
        assert pos.is_closed == False

    def test_add_to_long_position(self):
        """加仓: 均价重新计算"""
        pos = create_position(side="LONG", qty=1.0, avg_price=50000)
        fill = create_fill(side="BUY", qty=1.0, price=52000)
        pos.apply(fill)
        assert pos.quantity == 2.0
        assert pos.avg_entry_price == 51000  # (50000+52000)/2

    def test_partial_close(self):
        """部分平仓: 产生 realized_pnl"""
        pos = create_position(side="LONG", qty=2.0, avg_price=50000)
        fill = create_fill(side="SELL", qty=1.0, price=55000)
        pos.apply(fill)
        assert pos.quantity == 1.0
        assert pos.realized_pnl == 5000  # (55000-50000)*1.0

    def test_full_close(self):
        """全部平仓: is_closed = True"""
        pos = create_position(side="LONG", qty=1.0, avg_price=50000)
        fill = create_fill(side="SELL", qty=1.0, price=55000)
        pos.apply(fill)
        assert pos.quantity == 0
        assert pos.is_closed == True

    def test_from_events_rebuild(self):
        """Position.from_events() 重建 == 逐步 apply()"""
        events = load_fill_events("fixtures/fills_complex.json")
        pos_a = Position(events[0].instrument_id, events[0])
        for e in events[1:]:
            pos_a.apply(e)
        pos_b = Position.from_events(events[0].instrument_id, events)
        assert pos_a == pos_b
```

### 2.3 OrderProcessor 确定性测试

```python
# tests/unit/test_order_processor.py

class TestOrderProcessor:

    def test_deterministic_with_golden_file(self):
        """相同事件序列 → 相同状态结果 (golden file 对比)"""
        events = load_events("fixtures/order_events_basic.json")
        mock_bus = MockMessageBus()
        mock_cache = MockCache()
        processor = OrderProcessor(mock_bus, NullStateManager(), mock_cache)

        for event in events:
            processor.process(event)

        result = {
            "orders": mock_cache.get_all_orders_snapshot(),
            "positions": mock_cache.get_all_positions_snapshot(),
            "published_events": mock_bus.get_published_events(),
        }
        expected = load_golden("golden/order_events_basic_result.json")
        assert result == expected

    def test_fill_creates_position(self):
        """OrderFilled 事件触发新开仓"""

    def test_fill_updates_position(self):
        """后续 OrderFilled 更新持仓"""

    def test_fill_closes_position(self):
        """反向 OrderFilled 关闭持仓"""

    def test_bracket_order_atomicity(self):
        """Bracket Order 原子更新: 止损触发后止盈取消"""
```

### 2.4 RiskDecisionEvent 测试

基于 Thread A 裁决的新字段（decision, triggered_rules, risk_snapshot）。

```python
# tests/unit/test_risk_decision.py

class TestRiskDecisionEvent:

    def test_decision_approved(self):
        """信号通过: decision=APPROVED, triggered_rules=[]"""

    def test_decision_rejected(self):
        """信号拒绝: decision=REJECTED, triggered_rules 非空"""

    def test_decision_reduced(self):
        """信号降量: decision=REDUCED, 量在风控范围内"""

    def test_decision_enum_completeness(self):
        """decision 只能是 REJECTED|REDUCED|APPROVED"""

class TestTriggeredRules:

    def test_single_rule_trigger(self): ...
    def test_multiple_rules_trigger(self): ...
    def test_no_rules_when_approved(self): ...
    def test_rule_names_are_registered(self): ...
    def test_rules_ordered_by_priority(self): ...

class TestRiskSnapshot:

    def test_contains_required_fields(self):
        """必须包含 positions, account_balance, thresholds"""

    def test_reflects_current_state(self): ...
    def test_frozen_at_decision_time(self): ...
    def test_json_serializable(self): ...
    def test_no_decimal_types(self):
        """数值类型为 float 而非 Decimal (JSON 兼容)"""

class TestReducedDecision:

    def test_preserves_signal_direction(self): ...
    def test_reduced_quantity_within_limits(self): ...
    def test_reduced_vs_rejected_boundary(self): ...
```

### 2.5 FillModel 测试

```python
# tests/unit/test_fill_model.py

class TestBestPriceFillModel:
    def test_buy_fills_at_ask(self): ...
    def test_sell_fills_at_bid(self): ...
    def test_full_quantity_filled(self): ...

class TestSlippageFillModel:
    def test_buy_slippage_above_ask(self): ...
    def test_sell_slippage_below_bid(self): ...

class TestFillModelDeterminism:
    def test_fixed_seed_reproducible(self):
        """固定 random_seed=42，相同输入 → 相同输出"""
        model = SlippageFillModel(prob_slippage=0.5, random_seed=42)
        result_1 = model.get_fill_price(order, best_bid, best_ask)
        model_2 = SlippageFillModel(prob_slippage=0.5, random_seed=42)
        result_2 = model_2.get_fill_price(order, best_bid, best_ask)
        assert result_1 == result_2
```

### 2.6 MessageBus 测试

```python
# tests/unit/test_message_bus.py

class TestMessageBus:

    def test_publish_calls_all_handlers(self): ...
    def test_handler_exception_does_not_block_others(self): ...
    def test_no_handlers_logs_warning(self): ...
    def test_sequence_monotonic(self):
        """序号单调递增，无重复"""
    def test_send_is_alias_for_publish(self): ...
```

### 2.7 时钟泄漏检测

```python
# tests/unit/test_clock_leakage.py

def test_no_system_clock_in_core():
    """core/ 目录下不允许直接调用系统时间"""
    import ast, os
    forbidden = ["datetime.now", "datetime.utcnow", "time.time", "time.monotonic"]
    violations = []
    for root, _, files in os.walk("ztrade/core/"):
        for f in files:
            if f.endswith(".py"):
                path = os.path.join(root, f)
                source = open(path).read()
                for pattern in forbidden:
                    if pattern in source:
                        violations.append(f"{path}: {pattern}")
    assert violations == [], f"Clock leakage detected: {violations}"
```

### 2.8 共享组件无副作用 lint

```python
# tests/unit/test_core_purity.py

FORBIDDEN_IN_CORE = [
    r"datetime\.now\(\)",
    r"datetime\.utcnow\(\)",
    r"time\.time\(\)",
    r"import redis",
    r"import aiohttp",
    r"import requests",
    r"open\(",
]

def test_no_forbidden_imports_in_core():
    """core/ 目录下禁止直接 IO 和系统调用"""
    # 扫描 ztrade/core/ 目录，检测 FORBIDDEN_IN_CORE 中的模式
```

### 2.9 NullStateManager 验证

```python
# tests/unit/test_null_state_manager.py

def test_null_state_manager_no_side_effects():
    """NullStateManager 所有操作无副作用"""
    nsm = NullStateManager()
    nsm.sync_order(mock_order)
    nsm.update_position(mock_position)
    nsm.broadcast_event(mock_event)
    # 无异常，无外部调用
```

---

## 三、Layer 2: 集成测试

### 3.1 回测确定性验证

```python
# tests/integration/test_backtest_determinism.py

def test_same_input_same_output():
    """同一数据 + 同一参数 + 同一种子，跑两次结果 bit-for-bit 一致"""
    config = BacktestConfig(
        strategy="btc_trend",
        data="test_data/candles/btcusdt_2024_q1.parquet",
        fill_model=BestPriceFillModel(),
        random_seed=42,
    )
    result_1 = run_backtest(config)
    result_2 = run_backtest(config)
    assert result_1.events == result_2.events
    assert result_1.metrics == result_2.metrics
    assert result_1.final_positions == result_2.final_positions
```

### 3.2 事件溯源重建验证

```python
# tests/integration/test_event_sourcing_rebuild.py

def test_order_rebuild_from_events():
    """从事件序列重建 Order，与逐步 apply 一致"""
    events = load_events("fixtures/order_lifecycle.json")

    # 方法 A: 逐步 apply
    order = Order(events[0])
    for e in events[1:]:
        order.apply(e)

    # 方法 B: 从事件重建
    reader = EventReader()
    order_rebuilt = reader.rebuild_order(events[0].client_order_id)

    assert order == order_rebuilt
```

### 3.3 信号→风控→执行 端到端测试

```python
# tests/integration/test_signal_to_execution.py

def test_full_trading_flow():
    """完整交易流程: K线 → 信号 → 风控 → 下单 → 成交 → 持仓更新"""
    node = build_backtest_node(
        strategy="simple_ma_cross",
        data="test_data/candles/btcusdt_short.parquet",
    )
    node.run()

    # 验证有交易产生
    assert node.portfolio.total_trades > 0
    # 验证所有订单都经过风控
    assert node.metrics["total_signals"] == (
        node.metrics["approved_signals"] +
        node.metrics["reduced_signals"] +
        node.metrics["rejected_signals"]
    )
    # 验证所有已成交订单有对应持仓变更
    assert node.metrics["total_fills"] == node.metrics["position_events"]
```

### 3.4 回测中风控拒绝率验证

```python
# tests/integration/test_backtest_risk_rejection.py

def test_rejection_rate_calculation():
    """回测中 rejection_rate 和 reduction_rate 计算正确"""
    result = run_backtest(strategy="aggressive_strategy", data=test_data)
    total = result.metrics["total_signals"]
    rejected = result.metrics["rejected_signals"]
    reduced = result.metrics["reduced_signals"]
    approved = result.metrics["approved_signals"]
    assert total == rejected + reduced + approved
    assert result.metrics["rejection_rate"] == pytest.approx(rejected / total)
```

### 3.5 未收盘 K 线一致性

```python
# tests/integration/test_candle_consistency.py

def test_closed_candles_produce_identical_signals():
    """实时推送 vs 批量读取: 已收盘 K 线上的信号必须 100% 一致"""
    signals_streaming = run_with_streaming_candles(test_data)
    signals_batch = run_with_historical_candles(test_data)
    closed_s = [s for s in signals_streaming if s.candle_closed]
    closed_b = [s for s in signals_batch if s.candle_closed]
    assert closed_s == closed_b
```

---

## 四、Layer 3: 系统测试

### 4.1 事件录制回放 (P0)

利用 ADR-018 EventWriter 记录的实盘事件日志做回放验证。

```python
# tests/system/test_event_replay.py

def test_replay_live_events():
    """回放实盘事件日志，验证 OrderProcessor 输出一致"""
    live_events = load_jsonl("test_data/events/live_events_2024_01.jsonl")
    mock_bus = MockMessageBus()
    processor = OrderProcessor(mock_bus, NullStateManager(), MockCache())

    for event in live_events:
        processor.process(event)

    # 对比每个订单的最终状态
    for order_id, expected_status in load_golden("golden/live_orders_final.json"):
        actual = processor.cache.get_order(order_id)
        assert actual.status == expected_status
```

### 4.2 Paper vs Backtest 对比

```python
# tests/system/test_paper_vs_backtest.py

def test_signal_consistency():
    """Paper 和 Backtest 使用同一段数据，信号层面应 100% 一致"""
    # Paper: 真实行情 + PaperExecutor
    paper_signals = run_paper_mode(strategy, time_range)
    # Backtest: 历史数据 + BacktestExecutor
    backtest_signals = run_backtest_mode(strategy, same_data)

    # 已收盘 K 线上的信号方向一致率
    consistency = calculate_signal_consistency(paper_signals, backtest_signals)
    assert consistency > 0.995  # >99.5%
```

### 4.3 Redis 数据流一致性

```python
# tests/system/test_redis_data_flow.py

def test_state_sync_to_redis():
    """Trading Node 状态正确同步到 Redis"""
    node = build_live_node(exchange="binance_testnet")
    node.start()

    # 触发一笔交易
    node.inject_signal(test_signal)
    wait_for_condition(lambda: node.portfolio.total_trades > 0, timeout=30)

    # 验证 Redis 中的状态与内存一致
    redis_orders = redis.hgetall(f"state:binance:orders")
    local_orders = node.cache.get_all_orders()
    assert len(redis_orders) == len(local_orders)

    node.stop()
```

---

## 五、压力测试方案

### 5.1 性能基准指标

| 测试项 | 指标 | 目标 (P50) | 目标 (P95) | 目标 (P99) |
|--------|------|-----------|-----------|-----------|
| MessageBus 事件分发 | 延迟 | < 0.05ms | < 0.1ms | < 0.5ms |
| 信号→下单端到端 | 延迟 | < 5ms | < 10ms | < 50ms |
| OrderProcessor.process() | 延迟 | < 0.1ms | < 0.5ms | < 1ms |
| Redis SET (状态写入) | 延迟 | < 1ms | < 3ms | < 5ms |
| Redis PUBLISH (事件广播) | 延迟 | < 1ms | < 3ms | < 5ms |
| 回测速度 | 吞吐 | > 10,000 candles/s | - | - |
| MessageBus | 吞吐 | > 50,000 events/s | - | - |

### 5.2 MessageBus 吞吐量测试

```python
# tests/performance/test_messagebus_throughput.py

def test_messagebus_throughput():
    """MessageBus 每秒事件处理数"""
    bus = MessageBus()
    counter = AtomicCounter()
    bus.register("bench", lambda e: counter.increment())

    start = time.monotonic()
    for _ in range(100_000):
        bus.publish("bench", create_test_event())
    elapsed = time.monotonic() - start

    throughput = 100_000 / elapsed
    assert throughput > 50_000, f"Throughput {throughput:.0f} events/s below target"
```

### 5.3 端到端延迟测试

```python
# tests/performance/test_e2e_latency.py

def test_signal_to_order_latency():
    """信号生成到订单提交的端到端延迟"""
    latencies = []
    node = build_backtest_node_with_latency_tracking()
    node.run()

    latencies = node.get_latency_samples()
    p50 = percentile(latencies, 50)
    p95 = percentile(latencies, 95)
    p99 = percentile(latencies, 99)

    assert p50 < 5, f"P50 latency {p50}ms exceeds 5ms"
    assert p95 < 10, f"P95 latency {p95}ms exceeds 10ms"
    assert p99 < 50, f"P99 latency {p99}ms exceeds 50ms"
```

### 5.4 Redis 压力测试

```python
# tests/performance/test_redis_stress.py

def test_redis_high_frequency_write():
    """高频状态写入下的 Redis 性能"""
    # 模拟 3 个 Trading Node 同时写入
    results = parallel_redis_write(
        writers=3,
        writes_per_writer=10_000,
        key_pattern="state:{exchange}:position:*",
    )

    assert results.p99_latency < 5  # ms
    assert results.error_rate < 0.001  # < 0.1%

def test_redis_pubsub_throughput():
    """Redis Pub/Sub 高频广播"""
    # 模拟每秒 1000 条事件广播
    results = pubsub_benchmark(
        publishers=3,
        subscribers=1,
        messages=10_000,
        rate_per_sec=1000,
    )
    assert results.message_loss_rate == 0
```

### 5.5 WebSocket 连接稳定性

```python
# tests/performance/test_websocket_stability.py

def test_multi_exchange_websocket():
    """多交易所并发 WebSocket 连接 24h 稳定性"""
    connections = {
        "binance": connect_ws("wss://testnet..."),
        "okx": connect_ws("wss://testnet..."),
        "bybit": connect_ws("wss://testnet..."),
    }

    # 运行 24 小时
    stats = monitor_connections(connections, duration_hours=24)

    for exchange, s in stats.items():
        assert s.disconnect_count < 10, f"{exchange}: too many disconnects"
        assert s.reconnect_success_rate > 0.99
        assert s.max_gap_seconds < 60  # 最大数据间隙
```

### 5.6 内存泄漏检测

```python
# tests/performance/test_memory_leak.py

def test_no_memory_leak_in_backtest():
    """长时间回测无内存泄漏"""
    import tracemalloc
    tracemalloc.start()

    for i in range(10):
        run_backtest(strategy="btc_trend", data=large_dataset)
        snapshot = tracemalloc.take_snapshot()
        if i > 0:
            growth = snapshot.compare_to(baseline, "lineno")
            total_growth = sum(s.size_diff for s in growth if s.size_diff > 0)
            # 每次迭代内存增长不超过 10MB
            assert total_growth < 10 * 1024 * 1024

def test_order_cache_cleanup():
    """终态订单在 TTL 后被清理 (ADR-014)"""
    # 创建大量订单，推进到终态
    for _ in range(10_000):
        create_and_fill_order()

    # 模拟 7 天后
    simulate_time_pass(days=7)
    cache.run_cleanup()

    # 终态订单已清理
    assert cache.order_count() < 100
```

### 5.7 AI 指标写入开销测试

```python
# tests/performance/test_ai_metrics_overhead.py

def test_metrics_write_latency_overhead():
    """AI 指标写入不影响交易延迟"""
    latencies_without = measure_order_latency(n=10_000, ai_metrics=False)
    latencies_with = measure_order_latency(n=10_000, ai_metrics=True)

    overhead_p99 = percentile(latencies_with, 99) - percentile(latencies_without, 99)
    assert overhead_p99 < 1.0  # < 1ms p99

def test_ai_metrics_memory():
    """24h AI 指标 Redis 内存占用 < 100MB"""
    simulate_metrics_write(duration_hours=24, write_interval_sec=1, num_metrics=50)
    memory = redis.info("memory")["used_memory"]
    assert memory < 100 * 1024 * 1024
```

---

## 六、仿真验证方案

### 6.1 Paper Trading 验证

**目的：** 实盘策略先在模拟盘运行 N 天，确认行为符合预期。

| 验证项 | 方法 | 通过条件 |
|--------|------|----------|
| 信号方向与回测一致 | 同期回测对比 | 一致率 > 99.5% |
| 订单执行无异常 | 检查 OrderEvent 日志 | 无 InvalidStateTransition |
| PnL 在预期范围 | 与回测 PnL 对比 | 偏差 < 5%/月 |
| 风控规则正常触发 | 检查 RiskDecisionEvent | rejection_rate 在预期范围 |
| 止损保护正常 | 检查 ProtectionEngine 日志 | unprotected_position_count = 0 |

### 6.2 历史回放验证 (ADR-018 事件溯源)

**目的：** 用实盘历史事件回放，验证 OrderProcessor 行为一致。

```
实盘运行时:
  EventWriter → JSONL 文件 (所有 OrderEvent / PositionEvent)

验证时:
  读取 JSONL → 逐事件喂给 OrderProcessor → 对比最终状态
```

**预期结果：** Order/Position 最终状态 100% 一致（0 偏差）。

### 6.3 极端行情仿真

| 场景 | 模拟方法 | 验证项 |
|------|----------|--------|
| 闪崩 (-10% / 1min) | 注入极端 K 线数据 | 止损触发、ProtectionEngine 本地监控兜底 |
| 流动性枯竭 | FillModel 设置 prob_fill=0.1 | 部分成交处理、挂单超时 |
| 价格跳空 | K 线数据中插入缺口 | 止损滑点处理、Position PnL 计算 |
| 交易所维护 | 模拟 WebSocket 断开 30min | DEGRADED 状态转换、恢复后数据补全 |

### 6.4 故障注入测试

| 故障场景 | 注入方式 | 预期行为 | 验证方法 |
|----------|----------|----------|----------|
| 网络中断 | 断开 WebSocket | 进入 DEGRADED，禁止新开仓 | 状态断言 |
| Redis 超时 | 注入延迟 | 短暂(<30s): 禁止开仓允许平仓; 持续(>30s): 禁止所有交易 | ADR-014 规则验证 |
| 交易所 429 限频 | Mock 返回 429 | 等待 Retry-After 后重试 | 重试次数断言 |
| API Key 无效 | Mock 返回 401 | FATAL 错误，进程停止 | exit code = 2 |
| 止损提交失败 | Mock ExecutionAdapter 返回错误 | 重试 3 次 → 升级处理 (ADR-015) | 升级流程断言 |
| Redis 短暂不可用 | 停止 Redis 10s | L1 本地缓存兜底，stale 数据标记 | 数据新鲜度校验 |

---

## 七、回测结果验证

### 7.1 回测 vs Paper Trading 对比方法论

```
Step 1: 选取同一时间段（至少 30 天）
Step 2: 使用相同策略配置 (config.yaml 快照)
Step 3: Paper 模式运行策略
Step 4: 同期数据跑回测 (BestPriceFillModel)
Step 5: 对比指标:
  - 信号方向一致率 (目标 > 99.5%)
  - 累计 PnL 偏差 (目标 < 5%/月)
  - 最大单笔 PnL 偏差 (目标 < 1%)
  - Drawdown 偏差 (目标 < 2%)
```

### 7.2 过拟合检测

| 方法 | 实现 | 通过条件 |
|------|------|----------|
| **Walk-forward** | 将数据分为 N 个窗口，每次用前 K 个窗口训练，后 1 个窗口验证 | 所有窗口 Sharpe > 0 |
| **Out-of-sample** | 保留 20% 数据不参与策略开发，最后验证 | OOS Sharpe > 0.5 * IS Sharpe |
| **Monte Carlo 排列** | 随机打乱信号顺序，计算 PnL 分布 | 原始 PnL > 95% 排列结果 |

### 7.3 交易成本建模准确性

```python
def test_fee_model_accuracy():
    """FeeModel 与实际手续费的偏差"""
    # 收集实盘交易的真实手续费
    live_fees = load_live_trade_fees()

    # 用 FeeModel 计算同样交易的预期手续费
    for trade in live_fees:
        expected = fee_model.calculate(trade.price, trade.quantity)
        actual = trade.actual_fee
        deviation = abs(expected - actual) / actual
        assert deviation < 0.05  # < 5% 偏差
```

---

## 八、回测一致性检查清单 (ConsistencyTestSuite)

综合议题 B 跨角色讨论结论。

### 8.1 偏差分类原则

| 偏差类型 | 定义 | 容忍度 | 处理方式 |
|----------|------|--------|----------|
| **确定性偏差** | 相同输入 → 不同输出 | **0%，是 bug** | CI 拦截 |
| **随机性偏差** | 滑点、延迟、部分成交 | 有量化阈值 | FillModel 调优 |

### 8.2 量化偏差阈值

| 指标 | 阈值 | 说明 |
|------|------|------|
| 事件序列一致性 | **100%** | 不可妥协 |
| 信号方向一致率 | **> 99.5%** | 排除 DEGRADED 后应 = 100% |
| 成交价格偏差 | **< 0.05% (BTC), < 0.2% (小币)** | 按流动性分级 |
| 累计 PnL 偏差 | **< 5%/月, < 10%/年** | 按时间窗口分级 |
| 最大单笔 PnL 偏差 | **< 1%** | 防止均值掩盖异常 |
| Drawdown 偏差 | **< 2%** | MaxDrawdown 绝对差异 |
| 信号延迟偏差 | **< 500ms** | Paper vs Live |

### 8.3 配置快照规范

每次回测必须输出完整快照，保证可重复性：

```yaml
strategy:
  name: btc_trend
  version: "abc123"           # git commit hash
  parameters: { ... }
risk:
  rules: { ... }
fill_model:
  type: SlippageFillModel
  params: { slippage_ticks: 1 }
fee_model:
  maker: 0.0002
  taker: 0.0005
data:
  source: "data/candles/binance/BTCUSDT/1h/"
  range: "2024-01-01 ~ 2024-12-01"
  candle_count: 8760
clock:
  type: SimulatedClock
random_seed: 42
```

---

## 九、AI 自治层测试方案

综合议题 C 跨角色讨论结论。

### 9.1 AI 权限模型测试

| 测试场景 | 操作 | 预期结果 |
|----------|------|----------|
| Level 1 自动执行 | SET_LOG_LEVEL | status=EXECUTED |
| Level 2 需确认 | STOP_STRATEGY | status=PENDING_CONFIRMATION |
| Level 2 确认后执行 | approve(proposal_id) | 策略实际停止 |
| Level 2 拒绝后不执行 | reject(proposal_id) | 策略继续运行 |
| Level 2 超时 | 30 分钟无响应 | status=TIMEOUT_REJECTED (默认拒绝) |
| Level 3 仅建议 | DEPLOY_VERSION | status=SUGGESTION_RECORDED |
| 禁止操作 | PLACE_ORDER | status=FORBIDDEN |
| 参数变更 < 20% | 调整 risk_threshold | 允许（进入审批流程） |
| 参数变更 > 20% | 调整 risk_threshold | status=REJECTED_SAFETY_LIMIT |
| 频率限制 | 10+ 操作/分钟 | status=RATE_LIMITED |
| 降低采样率 | SET_SAMPLING_RATE(0.5) | status=REJECTED (只能提高不能降低) |
| 敏感参数 | 调整 max_drawdown_limit | 即使 < 5% 也不自动审批 |
| 每日上限 | 第 4 次自动审批 | status=REJECTED (daily_limit) |

### 9.2 AI 沙箱验证流程测试

```
Stage 1 (回测): 退化参数 → 拦截
Stage 2 (Paper): 异常信号频率 → 拦截
Stage 3 (审批): 超时 → 默认拒绝
Stage 4 (灰度): Drawdown 超限 → 自动回滚
Happy path: 微调参数 → 通过全部 Stage → 应用
```

### 9.3 AI 回滚机制测试

| 测试场景 | 触发条件 | 预期行为 |
|----------|----------|----------|
| Drawdown 超限 | > 15% | 自动回滚，无需审批 |
| 异常事件激增 | > 3x 基线 | 自动回滚，无需审批 |
| 回滚后重新应用 | 同一参数 | BLOCKED，需人工审批 |
| 紧急场景 AI 平仓 | FAILED + 未保护持仓 | FORBIDDEN (由 ProtectionEngine 兜底) |

### 9.4 AI 隔离性测试

```python
def test_ai_crash_no_impact():
    """AI Agent SIGKILL → Trading Node 继续 RUNNING"""

def test_ai_slow_no_blocking():
    """AI Agent 响应 30s → 信号处理 < 1s"""
```

---

## 十、监控与可观测性

### 10.1 关键指标采集点

**交易链路指标 (Prometheus 格式)：**

```
# MessageBus
ztrade_messagebus_events_total{topic}          # 事件总数
ztrade_messagebus_latency_ms{topic, quantile}  # 分发延迟

# 订单执行
ztrade_order_submit_latency_ms{exchange, quantile}  # 提交延迟
ztrade_order_fill_rate{exchange}                     # 成交率
ztrade_order_partial_fill_rate{exchange}              # 部分成交率

# 风控
ztrade_risk_rejection_rate{strategy}            # 信号拒绝率
ztrade_risk_reduction_rate{strategy}            # 信号降量率
ztrade_risk_rule_trigger_count{rule_name}       # 各规则触发次数

# 持仓保护
ztrade_protection_setup_latency_ms{quantile}    # 止损设置延迟
ztrade_protection_failure_rate                   # 止损失败率
ztrade_protection_local_trigger_count            # 本地止损触发次数
ztrade_unprotected_position_count                # 未保护持仓数 (CRITICAL if > 0)

# 连接状态
ztrade_connection_status{exchange, type}         # 1=connected, 0=disconnected
ztrade_connection_latency_ms{exchange, type, quantile}  # 连接延迟
ztrade_reconnect_count{exchange, type}           # 重连次数
```

**AI Agent 指标 (Redis JSON)：**

```
ai:metrics:{exchange}:snapshot    # 系统快照 (JSON)
ai:metrics:decisions:latest       # 最新决策记录
ai:metrics:actions:pending        # 待审批操作
```

### 10.2 告警规则

| 告警 | 条件 | 级别 |
|------|------|------|
| 未保护持仓 | unprotected_position_count > 0 | CRITICAL |
| 进程 FAILED | node_status == "FAILED" | CRITICAL |
| 心跳超时 | heartbeat_age > 30s | CRITICAL |
| 止损失败率 | failure_rate > 1% | ERROR |
| 进入 DEGRADED | node_status == "DEGRADED" | WARNING |
| 连接断开 > 1min | connection_status == 0 for 60s | WARNING |
| 订单延迟异常 | submit_latency_p99 > 100ms | WARNING |
| 风控拒绝率异常 | rejection_rate > 50% (持续 1h) | WARNING |
| AI Agent 不可用 | ai_agent_heartbeat > 60s | WARNING |

---

## 十一、测试环境设计

### 11.1 Testnet 配置

| 交易所 | Testnet URL | 用途 |
|--------|-------------|------|
| Binance | testnet.binancefuture.com | Paper + 系统测试 |
| OKX | aws.okx.com (demo) | Paper + 系统测试 |
| Bybit | testnet.bybit.com | Paper + 系统测试 |

### 11.2 测试数据集管理

```
test_data/
├── candles/                      # 固定历史 K 线 (Parquet)
│   ├── btcusdt_2024_q1.parquet   # BTC 2024 Q1 (标准测试集)
│   ├── ethusdt_2024_q1.parquet
│   └── edge_cases/
│       ├── flash_crash.parquet   # 闪崩场景
│       ├── low_liquidity.parquet # 低流动性
│       └── gap.parquet           # 价格跳空
├── events/                       # 实盘事件记录 (脱敏)
│   └── live_events_sample.jsonl
├── golden/                       # 期望结果 (golden files)
│   ├── order_events_basic_result.json
│   └── live_orders_final.json
└── fixtures/                     # 测试 fixture
    ├── order_events_basic.json
    ├── order_events_bracket.json
    └── fills_complex.json
```

### 11.3 CI/CD 流水线

```yaml
# .github/workflows/test.yml

stages:
  # Stage 1: 快速反馈 (< 2min)
  lint:
    - ruff check ztrade/
    - python tests/unit/test_core_purity.py      # 无副作用 lint
    - python tests/unit/test_clock_leakage.py     # 时钟泄漏检测

  # Stage 2: 单元测试 (< 3min)
  unit:
    - pytest tests/unit/ -v --tb=short
    needs: [lint]

  # Stage 3: 集成测试 (< 5min)
  integration:
    - pytest tests/integration/ -v --tb=short
    needs: [unit]

  # Stage 4: 系统测试 (发版时, < 30min)
  system:
    services: [redis]
    - pytest tests/system/ -v
    when: release_branch

  # Stage 5: 压力测试 (手动触发)
  performance:
    services: [redis]
    - pytest tests/performance/ -v --timeout=3600
    when: manual
```

---

## 十二、测试用例总览矩阵

| 层级 | 类别 | 用例数 | 频率 | 环境 |
|------|------|--------|------|------|
| L1 | Order 状态机 | 20+ | 每次提交 | 无依赖 |
| L1 | Position 实体 | 10+ | 每次提交 | 无依赖 |
| L1 | OrderProcessor | 10+ | 每次提交 | 无依赖 |
| L1 | RiskDecisionEvent | 18 | 每次提交 | 无依赖 |
| L1 | FillModel | 8+ | 每次提交 | 无依赖 |
| L1 | MessageBus | 5+ | 每次提交 | 无依赖 |
| L1 | 时钟/纯净性 lint | 2 | 每次提交 | 无依赖 |
| L2 | 回测确定性 | 3+ | 每次提交 | Parquet |
| L2 | 事件溯源重建 | 3+ | 每次提交 | Parquet |
| L2 | 端到端交易流程 | 5+ | 每次提交 | Parquet |
| L2 | K 线一致性 | 2+ | 每次提交 | Parquet |
| L3 | 事件回放 | 3+ | 每周 | Redis |
| L3 | Paper vs Backtest | 3+ | 每周 | Redis |
| L3 | Redis 数据流 | 5+ | 每周 | Redis |
| L4 | 吞吐量/延迟 | 5+ | 每月 | Redis |
| L4 | WebSocket 稳定性 | 3+ | 每月 | Testnet |
| L4 | 内存泄漏 | 3+ | 每月 | Redis |
| L4 | AI 指标开销 | 3+ | 每月 | Redis |
| - | AI 权限模型 | 13+ | 每次提交 | 无依赖 |
| - | AI 沙箱/回滚 | 8+ | 每周 | Redis |
| - | AI 隔离性 | 2+ | 每周 | Redis |
| - | 故障注入 | 6+ | 每月 | Redis |
| **总计** | | **140+** | | |

---

## 附录 A: 组件共享划分

基于议题 B 跨角色讨论结论。

```
完全共享（同一份代码，回测/实盘/Paper 完全一致）：
  DataEngine, SignalEngine, RiskEngine, Portfolio,
  OrderProcessor, MessageBus, Order/Position 实体

抽象共享（接口 + 不同实现）：
  IDataSource, IExecutor, IClock

模式特有：
  回测: HistoricalDataSource, BacktestExecutor, SimulatedClock,
        NullStateManager, NullCommandHandler, FeeModel, FillModel, ReportGenerator
  实盘: MarketDataAdapter, LiveExecutor, SystemClock,
        StateManager, CommandHandler, ConnectionManager
  Paper: MarketDataAdapter, PaperExecutor, SystemClock,
         StateManager, CommandHandler, ConnectionManager
```

## 附录 B: 相关 ADR 索引

| ADR | 标题 | 对测试的影响 |
|-----|------|-------------|
| ADR-006 | Trading Node 内部组件划分 | 单元测试边界划分 |
| ADR-007 | 回测与实盘共用核心引擎 | 一致性验证的基础 |
| ADR-008 | 三种运行模式定义 | 测试环境矩阵 |
| ADR-009 | 时钟抽象规则 | 时钟泄漏检测 |
| ADR-012 | 进程生命周期管理 | 状态机测试、健康检查验证 |
| ADR-013 | 异常处理机制 | 故障注入测试场景来源 |
| ADR-014 | Cache 层架构设计 | 缓存一致性测试、TTL 验证 |
| ADR-015 | ProtectionEngine | 止损保护测试、升级处理验证 |
| ADR-018 | 事件溯源与回测一致性 | 事件回放测试、状态机全路径覆盖 |
| ADR-018-S1 | MessageBus 事件路由 | MessageBus 测试设计 |
