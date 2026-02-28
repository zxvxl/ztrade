# 命名规范

## Redis Key 命名

### 格式

```
{类型}:{交易所}:{资源}:{标识}
```

### 前缀定义

| 前缀 | 用途 | 示例 |
|------|------|------|
| `state:` | 状态数据 | `state:binance:position:BTCUSDT` |
| `cmd:` | 命令队列 | `cmd:binance` |
| `config:` | 配置数据 | `config:risk` |
| `pub:` | 发布频道 | `pub:binance:order` |

### 完整示例

```
# 状态
state:{exchange}:position:{symbol}   # 持仓
state:{exchange}:account             # 账户
state:{exchange}:orders              # 活动订单
state:{exchange}:candle:{symbol}:{interval}  # K线

# 命令
cmd:{exchange}           # 命令队列 (List)
cmd_result:{cmd_id}      # 命令结果 (String, TTL 60s)

# 配置
config:risk                  # 风控配置
config:strategy:{name}       # 策略配置
config:{exchange}:trading    # 交易开关

# 事件
pub:{exchange}:order    # 订单事件
pub:{exchange}:trade    # 成交事件
pub:{exchange}:alert    # 告警事件
pub:{exchange}:signal   # 信号事件
```

## 事件命名

### 格式

```
{动作}{资源}Event
```

### 示例

| 事件名 | 说明 |
|--------|------|
| CandleEvent | K 线事件 |
| SignalEvent | 信号事件 |
| OrderEvent | 订单事件 |
| PositionEvent | 持仓事件 |
| AccountEvent | 账户事件 |

## 命令命名

### 格式

```
{动作}_{资源}
```

### 示例

| 命令 | 说明 |
|------|------|
| START_STRATEGY | 启动策略 |
| STOP_STRATEGY | 停止策略 |
| CLOSE_POSITION | 平仓 |
| SIGNAL | 外部信号 |

## 接口命名

### 格式

```
I{名词}
```

### 示例

| 接口 | 说明 |
|------|------|
| IDataSource | 数据源接口 |
| IExecutor | 执行器接口 |
| IClock | 时钟接口 |
| IMessageBus | 消息总线接口 |

## 文件命名

### Python 模块

```
小写 + 下划线
```

| 示例 | 说明 |
|------|------|
| `data_engine.py` | 数据引擎 |
| `signal_engine.py` | 信号引擎 |
| `market_data_adapter.py` | 行情适配器 |

### 配置文件

```
小写 + 下划线 + .yaml
```

| 示例 | 说明 |
|------|------|
| `app.yaml` | 全局配置 |
| `risk.yaml` | 风控配置 |
| `btc_trend.yaml` | 策略配置 |
