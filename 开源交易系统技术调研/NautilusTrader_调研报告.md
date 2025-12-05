# Nautilus Trader 调研报告

**调研日期**: 2025-12-05  
**GitHub**: https://github.com/nautechsystems/nautilus_trader

---

## 一、基本信息

| 项目 | 内容 |
|------|------|
| 语言 | Rust核心 + Python(Cython/PyO3) |
| 定位 | 高性能算法交易平台 |
| 许可证 | LGPL-3.0 |
| Stars | ~6.3k |
| 公司 | Nautech Systems |
| 活跃度 | 非常活跃 |

---

## 二、系统架构

### 2.1 混合架构

```
┌─────────────────────────────────────────────────────────────┐
│                    Python API Layer                          │
│              (策略开发、配置、分析)                           │
├─────────────────────────────────────────────────────────────┤
│                  Cython/PyO3 Bindings                        │
├─────────────────────────────────────────────────────────────┤
│                    Rust Core Engine                          │
│  ┌─────────┐  ┌─────────┐  ┌─────────┐  ┌─────────┐       │
│  │ Event   │  │  Data   │  │Execution│  │  Risk   │       │
│  │ Engine  │  │ Engine  │  │ Engine  │  │ Engine  │       │
│  └─────────┘  └─────────┘  └─────────┘  └─────────┘       │
├─────────────────────────────────────────────────────────────┤
│                    Adapters Layer                            │
│   Binance | Bybit | IB | Databento | Coinbase | ...        │
└─────────────────────────────────────────────────────────────┘
```

### 2.2 核心特性

- **Rust 核心**：高性能、类型安全、线程安全
- **tokio 异步网络**：高效 I/O
- **纳秒级精度**：回测时间精度
- **回测-实盘一致**：同一套代码，无需修改

### 2.3 支持的集成

| 类别 | 平台 |
|------|------|
| 加密货币 | Binance, Bybit, Coinbase, OKX |
| 传统市场 | Interactive Brokers |
| 数据提供商 | Databento |
| 去中心化 | Hyperliquid |

---

## 三、策略开发

```python
from nautilus_trader.trading.strategy import Strategy
from nautilus_trader.model.data import Bar

class MovingAverageCrossover(Strategy):
    def __init__(self, config):
        super().__init__(config)
        self.fast_ma = None
        self.slow_ma = None
    
    def on_bar(self, bar: Bar):
        # 策略逻辑
        if self.fast_ma > self.slow_ma:
            self.submit_market_order(...)
```

---

## 四、优缺点

### 优点
1. **高性能**：Rust核心，百倍性能提升
2. **回测-实盘一致**：同一代码，零修改部署
3. **现代架构**：事件驱动，模块化适配器
4. **多资产支持**：FX、股票、期货、期权、加密货币
5. **高精度**：纳秒级时间分辨率

### 缺点
1. **学习曲线**：架构复杂，概念较多
2. **API不稳定**：2.x版本前API可能变化
3. **国内支持弱**：无A股/期货接口
4. **文档英文**：无中文文档

---

## 五、评分

| 维度 | 评分(1-10) |
|------|------------|
| 系统架构 | 10 |
| 性能 | 10 |
| 回测可靠性 | 9 |
| 工程质量 | 9 |
| 国内适用性 | 3 |
| 生态社区 | 7 |

**综合评分：8.0/10**

**适用场景**：
- 国际市场（加密货币、美股）
- 高频/算法交易
- 追求回测-实盘一致性
- 对性能和可靠性要求高
