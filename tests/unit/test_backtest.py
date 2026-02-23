"""Unit tests for backtest components: fill models, fee models, matching, metrics."""

import math
from decimal import Decimal

import pytest

from ztrade.backtest.fee_model import MakerTakerFeeModel, ZeroFeeModel
from ztrade.backtest.fill_model import (
    BestPriceFillModel, SlippageFillModel, VolumeAwareFillModel,
)
from ztrade.backtest.metrics import BacktestResult, MetricsCalculator, TradeRecord
from ztrade.backtest.simulated_matching import SimulatedMatching
from ztrade.core.entities.order import Order, OrderStatus
from ztrade.core.events.market import CandleEvent
from ztrade.core.events.order import OrderAccepted, OrderInitialized, OrderSubmitted


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _candle(
    instrument_id: str = "BTCUSDT",
    open_: str = "50000", high: str = "51000",
    low: str = "49000", close: str = "50500",
    volume: str = "100",
) -> CandleEvent:
    return CandleEvent(
        instrument_id=instrument_id,
        interval="1m",
        open=Decimal(open_),
        high=Decimal(high),
        low=Decimal(low),
        close=Decimal(close),
        volume=Decimal(volume),
        ts_open=1_000_000,
        ts_close=1_060_000,
        is_closed=True,
    )


def _limit_order(
    side: str = "BUY",
    price: str = "50000",
    qty: str = "1",
    status: OrderStatus = OrderStatus.ACCEPTED,
) -> Order:
    init = OrderInitialized(
        event_id="e1",
        client_order_id="C001",
        instrument_id="BTCUSDT",
        strategy_id="strat1",
        ts_event=1000,
        ts_init=1000,
        order_type="LIMIT",
        side=side,
        quantity=Decimal(qty),
        price=Decimal(price),
    )
    order = Order(init)
    if status != OrderStatus.INITIALIZED:
        order.apply(OrderSubmitted(
            event_id="e2", client_order_id="C001",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=1001, ts_init=1001,
        ))
        order.apply(OrderAccepted(
            event_id="e3", client_order_id="C001",
            instrument_id="BTCUSDT", strategy_id="strat1",
            ts_event=1002, ts_init=1002,
        ))
    return order


def _market_order(side: str = "BUY") -> Order:
    init = OrderInitialized(
        event_id="e1",
        client_order_id="C002",
        instrument_id="BTCUSDT",
        strategy_id="strat1",
        ts_event=1000,
        ts_init=1000,
        order_type="MARKET",
        side=side,
        quantity=Decimal("1"),
    )
    order = Order(init)
    order.apply(OrderSubmitted(
        event_id="e2", client_order_id="C002",
        instrument_id="BTCUSDT", strategy_id="strat1",
        ts_event=1001, ts_init=1001,
    ))
    order.apply(OrderAccepted(
        event_id="e3", client_order_id="C002",
        instrument_id="BTCUSDT", strategy_id="strat1",
        ts_event=1002, ts_init=1002,
    ))
    return order


def _stop_order(side: str = "SELL", stop_price: str = "49000") -> Order:
    init = OrderInitialized(
        event_id="e1",
        client_order_id="C003",
        instrument_id="BTCUSDT",
        strategy_id="strat1",
        ts_event=1000,
        ts_init=1000,
        order_type="STOP_MARKET",
        side=side,
        quantity=Decimal("1"),
        stop_price=Decimal(stop_price),
    )
    order = Order(init)
    order.apply(OrderSubmitted(
        event_id="e2", client_order_id="C003",
        instrument_id="BTCUSDT", strategy_id="strat1",
        ts_event=1001, ts_init=1001,
    ))
    order.apply(OrderAccepted(
        event_id="e3", client_order_id="C003",
        instrument_id="BTCUSDT", strategy_id="strat1",
        ts_event=1002, ts_init=1002,
    ))
    return order


# ---------------------------------------------------------------------------
# SimulatedMatching
# ---------------------------------------------------------------------------

class TestSimulatedMatching:
    m = SimulatedMatching()

    def test_market_order_always_fills(self):
        assert self.m.should_fill(_market_order(), _candle())

    def test_limit_buy_fills_when_low_reaches_price(self):
        # limit BUY @50000, candle low=49000 → fills
        assert self.m.should_fill(_limit_order("BUY", "50000"), _candle(low_="49000"))

    def test_limit_buy_no_fill_when_low_above_price(self):
        # limit BUY @48000, candle low=49000 → does not fill
        assert not self.m.should_fill(_limit_order("BUY", "48000"), _candle())

    def test_limit_sell_fills_when_high_reaches_price(self):
        # limit SELL @51000, candle high=51000 → fills
        assert self.m.should_fill(_limit_order("SELL", "51000"), _candle())

    def test_limit_sell_no_fill_when_high_below_price(self):
        # limit SELL @52000, candle high=51000 → does not fill
        assert not self.m.should_fill(_limit_order("SELL", "52000"), _candle())

    def test_stop_sell_fills_when_low_crosses(self):
        # SELL stop @49500, candle low=49000 → fills
        assert self.m.should_fill(_stop_order("SELL", "49500"), _candle())

    def test_stop_sell_no_fill_when_low_above(self):
        # SELL stop @48000, candle low=49000 → does not fill
        assert not self.m.should_fill(_stop_order("SELL", "48000"), _candle())

    def test_stop_buy_fills_when_high_crosses(self):
        # BUY stop @50500, candle high=51000 → fills
        assert self.m.should_fill(_stop_order("BUY", "50500"), _candle())

    def test_wrong_instrument_no_fill(self):
        eth_candle = _candle(instrument_id="ETHUSDT")
        assert not self.m.should_fill(_market_order(), eth_candle)

    def test_initialized_order_no_fill(self):
        init_order = _limit_order(status=OrderStatus.INITIALIZED)
        assert not self.m.should_fill(init_order, _candle())


# Fix the candle helper to accept keyword-only arg
def _candle(
    instrument_id: str = "BTCUSDT",
    open_: str = "50000", high: str = "51000",
    low_: str = "49000", close: str = "50500",
    volume: str = "100",
) -> CandleEvent:
    return CandleEvent(
        instrument_id=instrument_id,
        interval="1m",
        open=Decimal(open_),
        high=Decimal(high),
        low=Decimal(low_),
        close=Decimal(close),
        volume=Decimal(volume),
        ts_open=1_000_000,
        ts_close=1_060_000,
        is_closed=True,
    )


# ---------------------------------------------------------------------------
# FillModel
# ---------------------------------------------------------------------------

class TestFillModels:

    def test_best_price_market_fills_at_open(self):
        m = BestPriceFillModel()
        order = _market_order("BUY")
        candle = _candle(open_="50100")
        assert m.fill_price(order, candle) == Decimal("50100")

    def test_best_price_limit_buy_fills_at_price(self):
        m = BestPriceFillModel()
        order = _limit_order("BUY", "50000")
        candle = _candle(open_="50200")  # open above price → fill at price
        assert m.fill_price(order, candle) == Decimal("50000")

    def test_slippage_buy_adds_slippage(self):
        m = SlippageFillModel(slippage_pct=Decimal("0.001"))
        order = _market_order("BUY")
        candle = _candle(open_="50000")
        price = m.fill_price(order, candle)
        assert price == Decimal("50000") * Decimal("1.001")

    def test_slippage_sell_subtracts_slippage(self):
        m = SlippageFillModel(slippage_pct=Decimal("0.001"))
        order = _market_order("SELL")
        candle = _candle(open_="50000")
        price = m.fill_price(order, candle)
        assert price == Decimal("50000") * Decimal("0.999")

    def test_volume_aware_more_slippage_for_large_order(self):
        small_order = _limit_order("BUY", "50000", qty="1")
        large_order = _limit_order("BUY", "50000", qty="1000")
        candle = _candle(volume="100")  # small candle volume

        m = VolumeAwareFillModel()
        small_price = m.fill_price(small_order, candle)
        large_price = m.fill_price(large_order, candle)
        assert large_price > small_price  # large order gets worse fill


# ---------------------------------------------------------------------------
# FeeModel
# ---------------------------------------------------------------------------

class TestFeeModels:

    def test_zero_fee(self):
        m = ZeroFeeModel()
        order = _market_order()
        assert m.commission(order, Decimal("1"), Decimal("50000")) == Decimal(0)

    def test_maker_taker_taker_for_market(self):
        m = MakerTakerFeeModel(maker_rate=Decimal("0.0002"), taker_rate=Decimal("0.0004"))
        order = _market_order()
        fee = m.commission(order, Decimal("1"), Decimal("50000"))
        assert fee == Decimal("50000") * Decimal("0.0004")

    def test_maker_taker_maker_for_limit(self):
        m = MakerTakerFeeModel(maker_rate=Decimal("0.0002"), taker_rate=Decimal("0.0004"))
        order = _limit_order()
        fee = m.commission(order, Decimal("1"), Decimal("50000"))
        assert fee == Decimal("50000") * Decimal("0.0002")


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

class TestMetrics:

    def _result_with_equity(self, values: list[float]) -> BacktestResult:
        result = BacktestResult()
        result.initial_equity = Decimal(str(values[0]))
        for i, v in enumerate(values):
            result.equity_curve.append((i * 60_000, Decimal(str(v))))
        return result

    def test_total_return_positive(self):
        result = self._result_with_equity([10000.0, 11000.0])
        MetricsCalculator().compute(result)
        assert result.total_return_pct == Decimal("10")

    def test_total_return_negative(self):
        result = self._result_with_equity([10000.0, 9000.0])
        MetricsCalculator().compute(result)
        assert result.total_return_pct == Decimal("-10")

    def test_max_drawdown_flat(self):
        result = self._result_with_equity([10000.0, 10000.0, 10000.0])
        MetricsCalculator().compute(result)
        assert result.max_drawdown_pct == Decimal("0")

    def test_max_drawdown_correct(self):
        # Peak 11000, trough 9900 → drawdown = (11000-9900)/11000 ≈ 10%
        result = self._result_with_equity([10000.0, 11000.0, 9900.0, 10500.0])
        MetricsCalculator().compute(result)
        dd = float(result.max_drawdown_pct)
        expected = (11000 - 9900) / 11000 * 100
        assert abs(dd - expected) < 0.01

    def test_sharpe_flat_returns_none(self):
        result = self._result_with_equity([10000.0])
        MetricsCalculator().compute(result)
        assert result.sharpe_ratio is None

    def test_win_rate_all_wins(self):
        result = BacktestResult()
        result.equity_curve = [(0, Decimal("10000")), (1, Decimal("11000"))]
        result.initial_equity = Decimal("10000")
        result.trades = [
            TradeRecord("BTC", "s1", "LONG", Decimal("50000"), Decimal("52000"),
                        Decimal("1"), Decimal("0"), 0, 1000),
            TradeRecord("BTC", "s1", "LONG", Decimal("50000"), Decimal("51000"),
                        Decimal("1"), Decimal("0"), 0, 1000),
        ]
        MetricsCalculator().compute(result)
        assert result.win_rate_pct == Decimal("100")

    def test_signal_rejection_rate(self):
        result = BacktestResult()
        result.equity_curve = [(0, Decimal("10000"))]
        result.initial_equity = Decimal("10000")
        result.total_signals = 10
        result.rejected_signals = 3
        MetricsCalculator().compute(result)
        assert result.signal_rejection_rate_pct == Decimal("30")

    def test_profit_factor(self):
        result = BacktestResult()
        result.equity_curve = [(0, Decimal("10000")), (1, Decimal("10000"))]
        result.initial_equity = Decimal("10000")
        result.trades = [
            TradeRecord("BTC", "s1", "LONG", Decimal("100"), Decimal("110"),
                        Decimal("1"), Decimal("0"), 0, 1),  # +10
            TradeRecord("BTC", "s1", "LONG", Decimal("100"), Decimal("95"),
                        Decimal("1"), Decimal("0"), 0, 1),   # -5
        ]
        MetricsCalculator().compute(result)
        assert result.profit_factor == Decimal("2")  # 10 / 5


# ---------------------------------------------------------------------------
# BacktestExecutor integration
# ---------------------------------------------------------------------------

class TestBacktestExecutor:

    def _make_executor(self):
        from datetime import datetime, timezone
        from ztrade.backtest.simulated_matching import BacktestExecutor
        from ztrade.execution.order_processor import OrderProcessor
        from ztrade.infra.cache import Cache
        from ztrade.infra.clock import SimulatedClock
        from ztrade.infra.message_bus import BacktestMessageBus

        clock = SimulatedClock(start_time=datetime(2024, 1, 1, tzinfo=timezone.utc))
        bus = BacktestMessageBus()
        cache = Cache("binance")
        events = []
        bus.subscribe("events.order.strat1", lambda e: events.append(e))
        executor = BacktestExecutor(clock=clock, cache=cache)
        processor = OrderProcessor(cache=cache, bus=bus)
        executor.set_processor(processor)
        return executor, events, processor

    def _register_order(self, processor, order):
        """Register an order with the OrderProcessor so it can process subsequent events."""
        # OrderProcessor needs the OrderInitialized event to create the order entry
        # We can get the init event from the order's events list
        init_event = order.events[0]  # First event is always OrderInitialized
        processor.process(init_event)

    def test_market_order_fills_on_submit(self):
        from ztrade.core.events.order import OrderFilled
        from ztrade.execution.order_processor import OrderProcessor
        from ztrade.infra.cache import Cache
        from ztrade.infra.clock import SimulatedClock
        from ztrade.infra.message_bus import BacktestMessageBus
        from ztrade.backtest.simulated_matching import BacktestExecutor
        from datetime import datetime, timezone

        clock = SimulatedClock(start_time=datetime(2024, 1, 1, tzinfo=timezone.utc))
        bus = BacktestMessageBus()
        cache = Cache("binance")
        # Seed a candle so the executor has a price for MARKET fill
        cache.add_candle("BTCUSDT", "1m", _candle(open_="50000"))
        events = []
        bus.subscribe("events.order.strat1", lambda e: events.append(e))
        executor = BacktestExecutor(clock=clock, cache=cache)
        processor = OrderProcessor(cache=cache, bus=bus)
        executor.set_processor(processor)

        order = _market_order("BUY")
        self._register_order(processor, order)
        executor.submit_order(order)
        fills = [e for e in events if isinstance(e, OrderFilled)]
        assert len(fills) == 1

    def test_limit_order_fills_on_candle(self):
        from ztrade.core.events.order import OrderFilled
        executor, events, processor = self._make_executor()
        order = _limit_order("BUY", "50000")
        self._register_order(processor, order)
        executor.submit_order(order)
        assert executor.pending_count == 1

        candle = _candle(low_="49000")  # low crosses limit
        executor.on_candle(candle)
        fills = [e for e in events if isinstance(e, OrderFilled)]
        assert len(fills) == 1
        assert executor.pending_count == 0

    def test_limit_order_does_not_fill_when_not_crossed(self):
        from ztrade.core.events.order import OrderFilled
        executor, events, processor = self._make_executor()
        order = _limit_order("BUY", "48000")  # limit below candle low
        self._register_order(processor, order)
        executor.submit_order(order)
        executor.on_candle(_candle())  # low=49000, limit=48000 → no fill
        fills = [e for e in events if isinstance(e, OrderFilled)]
        assert len(fills) == 0
        assert executor.pending_count == 1

    def test_cancel_removes_from_pending(self):
        executor, _, processor = self._make_executor()
        order = _limit_order("BUY", "48000")
        self._register_order(processor, order)
        executor.submit_order(order)
        assert executor.pending_count == 1
        executor.cancel_order("C001")
        assert executor.pending_count == 0
