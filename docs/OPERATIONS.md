# Z-Trade 操作指南

> OKX 多策略自动化交易系统 — Paper / Live 双模式

---

## 目录

1. [系统概览](#系统概览)
2. [环境要求](#环境要求)
3. [快速启动（Paper 模式）](#快速启动paper-模式)
4. [生产部署（Live 模式）](#生产部署live-模式)
5. [配置参考](#配置参考)
6. [管理后台](#管理后台)
7. [TradingView Webhook](#tradingview-webhook)
8. [AI 自治层](#ai-自治层)
9. [回测](#回测)
10. [常见问题](#常见问题)

---

## 系统概览

```
TradingView / 自定义信号
         │
         ▼  Webhook / MessageBus
  ┌─────────────┐
  │ SignalEngine │  策略评估（MA Cross / 自定义）
  └──────┬──────┘
         │ SignalEvent
  ┌──────▼──────┐
  │  RiskEngine  │  六重风控规则（日亏/单笔/仓位/保证金等）
  └──────┬──────┘
         │ RiskDecisionEvent (APPROVED / REJECTED)
  ┌──────▼──────────┐
  │ ExecutionEngine  │  下单 / 撤单
  │  OKXExecutor    │  ← live 模式
  │  PaperExecutor  │  ← paper 模式
  └──────┬──────────┘
         │
  ┌──────▼──────┐
  │  Portfolio   │  实时盈亏 / 净值曲线
  └─────────────┘
         │
  ┌──────▼──────────┐
  │  AI Autonomy    │  Claude Haiku 分析 + Telegram 审批
  └─────────────────┘
         │
  ┌──────▼──────┐
  │  WebAPI      │  REST + WebSocket
  │  Admin UI    │  Vue3 深色交易界面
  └─────────────┘
```

---

## 环境要求

| 依赖 | 版本 | 说明 |
|------|------|------|
| Python | 3.11+ | 推荐使用 pyenv 管理 |
| Redis | 6.x+ | 可选，用于跨进程命令传递 |
| websocket-client | 1.x | pip 自动安装 |
| pydantic | 2.x | pip 自动安装 |

```bash
# 克隆后安装
pip install -e ".[dev]"

# 验证安装
python -m pytest tests/unit/ -q
# 期望输出：XXX passed
```

---

## 快速启动（Paper 模式）

Paper 模式下无需 OKX 密钥，所有交易在内存中模拟。

### 方式一：直接 Python 启动

```python
# main.py
from ztrade.trading_node.node import TradingNode
from ztrade.webapi import deps
import uvicorn, threading

# 1. 创建并启动交易节点
node = TradingNode(
    exchange="okx",
    mode="paper",
    config={
        "symbols": ["BTC-USDT", "ETH-USDT"],
    }
)
node.start()

# 2. 注册到 WebAPI
deps.register_node("okx", node)

# 3. 启动 WebAPI（浏览器访问 http://localhost:8080/admin）
from ztrade.webapi.app import app
uvicorn.run(app, host="0.0.0.0", port=8080)
```

```bash
python main.py
```

### 方式二：环境变量启动

```bash
export ZTRADE_EXCHANGE=okx
export ZTRADE_MODE=paper

python -c "
from ztrade.core.config import TradingConfig
from ztrade.trading_node.node import TradingNode
from ztrade.webapi import deps
from ztrade.webapi.app import app
import uvicorn

cfg = TradingConfig.from_env()
node = TradingNode(exchange=cfg.exchange, mode=cfg.mode,
                   config=cfg.to_node_config())
node.start()
deps.register_node(cfg.exchange, node)
uvicorn.run(app, host='0.0.0.0', port=8080)
"
```

---

## 生产部署（Live 模式）

> ⚠️ **操作真实资金前，请务必在 OKX 模拟盘（okx_demo=True）充分验证。**

### 1. 创建 OKX API Key

1. 登录 OKX → 右上角头像 → **API 管理** → **创建 API**
2. 权限勾选：**交易**（无需提现权限）
3. 绑定 IP（推荐，提升安全性）
4. 保存：`api_key`、`api_secret`、`passphrase`

### 2. 配置文件

创建 `config.yaml`：

```yaml
# config.yaml
exchange: okx
mode: live           # 改为 live 接入真实交易

symbols:
  - BTC-USDT
  - ETH-USDT

# OKX 凭证
okx_api_key: "your-api-key"
okx_api_secret: "your-api-secret"
okx_passphrase: "your-passphrase"
okx_demo: false      # true = 模拟盘，false = 实盘

# 管理后台鉴权（强烈建议设置）
api_key: "your-admin-key"

# Webhook 签名（TradingView 接入时设置）
webhook_secret: "your-webhook-secret"

# AI 自治（可选）
anthropic_api_key: "sk-ant-..."
telegram_token: "bot-token"
telegram_chat_id: "your-chat-id"

# 日志
audit_log: "logs/ai_audit.jsonl"
```

### 3. 启动

```python
# main.py
from ztrade.core.config import TradingConfig
from ztrade.trading_node.node import TradingNode
from ztrade.webapi import deps
from ztrade.webapi.app import app
import uvicorn

cfg = TradingConfig.from_yaml("config.yaml")
node = TradingNode(
    exchange=cfg.exchange,
    mode=cfg.mode,
    config=cfg.to_node_config()
)
node.start()
deps.register_node(cfg.exchange, node)
uvicorn.run(app, host="0.0.0.0", port=8080)
```

```bash
# 后台运行
nohup python main.py > logs/ztrade.log 2>&1 &
```

### 4. 开机自启（systemd）

```ini
# /etc/systemd/system/ztrade.service
[Unit]
Description=Z-Trade OKX Trading System
After=network.target redis.service

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/opt/z-trade
ExecStart=/opt/venv/bin/python main.py
Restart=on-failure
RestartSec=10
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

```bash
systemctl enable ztrade
systemctl start ztrade
systemctl status ztrade
```

---

## 配置参考

### 环境变量（所有配置均可从环境变量加载）

| 变量名 | 说明 | 示例 |
|--------|------|------|
| `ZTRADE_EXCHANGE` | 交易所 | `okx` |
| `ZTRADE_MODE` | 模式 | `paper` / `live` |
| `OKX_API_KEY` | OKX API Key | `abc123` |
| `OKX_API_SECRET` | OKX Secret | `def456` |
| `OKX_PASSPHRASE` | OKX Passphrase | `mypass` |
| `OKX_DEMO` | 是否模拟盘 | `true` / `false` |
| `ZTRADE_API_KEY` | 管理后台 Key | `admin-key` |
| `ZTRADE_WEBHOOK_SECRET` | Webhook HMAC 密钥 | `wh-secret` |
| `ANTHROPIC_API_KEY` | Claude API Key | `sk-ant-...` |
| `TELEGRAM_TOKEN` | Telegram Bot Token | `123:ABC...` |
| `TELEGRAM_CHAT_ID` | Telegram 聊天 ID | `@your_channel` |
| `REDIS_URL` | Redis 连接串 | `redis://localhost:6379` |

### 风控规则默认值

| 规则 | 说明 | 默认触发 |
|------|------|---------|
| R1 日亏损 | 当日亏损超过账户 X% | 5% |
| R2 单笔风险 | 单笔止损超过账户 X% | 2% |
| R3 品种持仓 | 单品种持仓超 X% | 20% |
| R4 品种日亏 | 单品种当日亏损超 X% | 3% |
| R5 保证金 | 可用保证金低于 X% | 10% |
| R6 系统停止 | 手动触发全局停止 | 管理员触发 |

---

## 管理后台

访问地址：`http://your-server:8080/admin`

### 登录

- 如果设置了 `ZTRADE_API_KEY`，输入对应的 key 后点击"连接"
- 未设置时直接点击"连接"即可（开发环境）

### 页面功能

| 页面 | 功能 |
|------|------|
| 总览 | 净值曲线、今日盈亏、持仓数、运行节点数 |
| 持仓 | 当前开仓列表、未实现盈亏、止损价 |
| 订单 | 历史订单、状态、成交价 |
| 风控 | 六重规则实时状态、已用 / 限额进度条 |
| 回测 | 输入参数、执行回测、查看指标和收益曲线 |
| 系统 | 节点状态、启停操作（暂停/恢复/关闭） |
| AI 控制台 | AI 引擎状态、待审批操作、决策历史、审计日志 |

### WebSocket 实时推送

管理后台通过 WebSocket 接收实时数据：
- 持仓变化
- 订单状态更新
- 系统告警

断线后自动指数退避重连（1s → 2s → 4s → ... → 30s）。

---

## TradingView Webhook

### 配置步骤

1. Admin UI → 系统页 → 复制 Webhook URL：
   ```
   https://your-server:8080/api/v1/webhook/tradingview
   ```

2. TradingView 告警 → Webhook URL 填入上述地址

3. 消息体格式：
   ```json
   {
     "strategy": "ma_cross",
     "exchange": "okx",
     "instrument_id": "BTC-USDT",
     "action": "LONG",
     "price": 42000,
     "stop_loss": 41000
   }
   ```
   - `action`: `LONG` / `SHORT` / `EXIT`

4. 如设置了 `ZTRADE_WEBHOOK_SECRET`，在 TradingView 告警头部加入：
   ```
   X-Webhook-Signature: sha256=<hmac_sha256_of_body>
   ```

### 测试 Webhook

```bash
curl -X POST https://your-server:8080/api/v1/webhook/tradingview \
  -H "Content-Type: application/json" \
  -H "X-Api-Key: your-admin-key" \
  -d '{"strategy":"test","exchange":"okx","instrument_id":"BTC-USDT","action":"LONG","price":42000,"stop_loss":41000}'
```

---

## AI 自治层

### 三级权限模型

| 级别 | 触发条件 | 处理方式 |
|------|---------|---------|
| TIER-1 AUTO | 普通告警、阈值调整 | 自动执行，仅记录日志 |
| TIER-2 NOTIFY | 可疑异常、轻度干预 | Telegram 通知，5 分钟内未操作自动批准 |
| TIER-3 REQUIRE | 高风险操作（暂停交易等） | Telegram inline 按钮审批，30 分钟未批准自动拒绝 |

### Telegram Bot 设置

1. 找 `@BotFather` 创建 Bot，获取 `token`
2. 向 Bot 发一条消息，然后访问：
   ```
   https://api.telegram.org/bot<TOKEN>/getUpdates
   ```
   获取 `chat_id`
3. 填入 config.yaml 或环境变量

### 异常检测规则

| 异常 | 触发条件 |
|------|---------|
| 高拒绝率 | 最近 20 次信号，拒绝率 > 80% |
| 频繁 R1 触发 | 60 分钟内日亏损规则触发 ≥ 2 次 |
| 系统停止 | RiskEngine 进入 HALTED 状态 |
| 严重告警 | 任何 CRITICAL 级别系统告警 |

---

## 回测

### 数据格式

回测引擎读取 Parquet 格式 K 线数据，目录结构：

```
data/
└── okx/
    └── BTC-USDT/
        └── 1m/
            ├── 2024-01.parquet
            └── 2024-02.parquet
```

Parquet 文件列：`ts_open, open, high, low, close, volume`（时间戳为毫秒）

### API 方式回测

```bash
curl -X POST http://localhost:8080/api/v1/backtest \
  -H "Content-Type: application/json" \
  -H "X-Api-Key: your-admin-key" \
  -d '{
    "exchange": "okx",
    "instrument_id": "BTC-USDT",
    "interval": "1m",
    "start_date": "2024-01-01",
    "end_date": "2024-03-01",
    "initial_balance": 10000,
    "strategy": "ma_cross",
    "strategy_params": {"fast_period": 10, "slow_period": 30}
  }'
```

### 回测指标说明

| 指标 | 说明 |
|------|------|
| `total_return_pct` | 总收益率 % |
| `max_drawdown_pct` | 最大回撤 % |
| `sharpe_ratio` | 夏普比率（年化）|
| `sortino_ratio` | 索提诺比率 |
| `win_rate_pct` | 胜率 % |
| `profit_factor` | 盈亏比 |
| `num_trades` | 总交易次数 |
| `signal_rejection_rate_pct` | 信号被风控拒绝率 % |

---

## 常见问题

### Q: 启动后看不到持仓数据？
Paper 模式下需要先有信号触发交易。在 Admin UI → 系统页，确认节点状态为 **RUNNING**。

### Q: WebSocket 一直显示 Offline？
检查 WebAPI 是否正常启动（`http://localhost:8080/health` 返回 `{"status":"ok"}`）。

### Q: OKX 下单报错 `invalid signature`？
- 检查服务器时间是否同步（OKX 要求时间偏差 < 30 秒）
- 检查 `passphrase` 是否正确（大小写敏感）
- 检查 API Key 是否有**交易**权限

### Q: AI 层未启动，日志显示 `AI layer disabled`？
未配置 `anthropic_api_key` 时会降级到规则模式，不影响交易。配置后自动启用 Claude Haiku 分析。

### Q: 如何添加自定义策略？
继承 `BaseStrategy`，注册到 `SignalEngine`：

```python
from ztrade.signal.strategies.base import BaseStrategy

class MyStrategy(BaseStrategy):
    @property
    def strategy_id(self) -> str:
        return "my_strategy"

    @property
    def instruments(self) -> list[str]:
        return ["BTC-USDT"]

    def on_candle(self, candle):
        # 你的信号逻辑
        if self._should_long():
            self._emit_signal(SignalType.LONG, entry_price=candle.close, stop_loss=...)

signal_engine.register_strategy(MyStrategy(clock=clock, ...))
```

### Q: 如何同时运行多个交易所？
每个交易所启动一个 `TradingNode` 实例，分别注册到 WebAPI：

```python
okx_node = TradingNode(exchange="okx", mode="paper")
# bybit_node = TradingNode(exchange="bybit", mode="paper")

okx_node.start()
deps.register_node("okx", okx_node)
```

---

## 运行测试

```bash
# 单元测试
python -m pytest tests/unit/ -q

# 集成测试
python -m pytest tests/integration/ -q

# 全量 + 覆盖率
python -m pytest tests/ --cov=ztrade --cov-report=term-missing -q
```

---

*Z-Trade v1.0.0 — 仅用于研究与学习，实盘交易风险自负*
