# Z-Trade 参数配置热加载设计方案

**文档版本**: 1.0
**日期**: 2026-02-22
**架构师**: Config Architect
**状态**: 设计完成，待实现

---

## 1. 配置分层架构

### 1.1 三层配置体系

Z-Trade 将采用**三层配置**设计，每层有不同的生命周期和权限要求：

```
┌─────────────────────────────────────────────────────────────┐
│ 第1层：静态配置 (STATIC) — 启动参数                          │
│ 来源: ztrade/core/config.py (TradingConfig) / 环境变量       │
│ 生命周期: 需要重启才能生效                                    │
│ 示例:                                                       │
│  - exchange: "okx" | "binance" | "bybit"                   │
│  - mode: "paper" | "live"                                   │
│  - Redis连接信息 (redis_url)                                │
│  - 交易所凭证 (API keys, secrets)                           │
└─────────────────────────────────────────────────────────────┘
                          △
                      (重启级)
                          │
┌─────────────────────────────────────────────────────────────┐
│ 第2层：运行时配置 (DYNAMIC) — 热加载                         │
│ 来源: Redis Hash (config:{exchange}:risk / strategy)        │
│ 生命周期: 立即生效，不需要重启                               │
│ 权限: admin/risk_manager                                    │
│ 示例:                                                       │
│  - R1 阈值: -5% → -3% (日亏损限制)                           │
│  - R2 阈值: 2% → 1.5% (单笔风险)                            │
│  - R7 最大杠杆: 10x → 8x                                    │
│  - 策略参数: 移动平均线周期、阈值等                          │
└─────────────────────────────────────────────────────────────┘
                          △
                    (实时修改)
                          │
┌─────────────────────────────────────────────────────────────┐
│ 第3层：临时覆盖 (OVERRIDE) — 会话级                         │
│ 来源: Redis 临时键 (override:{exchange}:{param_path})       │
│ 生命周期: 可设置 TTL，用于紧急场景                           │
│ 权限: risk_controller / auto_controller (只能短期覆盖)      │
│ 示例:                                                       │
│  - 紧急风控: 临时禁用某规则                                  │
│  - A/B测试: 对某个信号源使用不同参数                         │
│  - 故障转移: 临时调整参数而不修改永久配置                    │
└─────────────────────────────────────────────────────────────┘
```

### 1.2 每层详细定义

#### 第1层：静态配置（需要重启）

这些参数**只能通过重启进程来修改**，因为改变它们会影响进程初始化：

| 参数 | 当前值 | 修改影响 | 修改方式 |
|------|--------|--------|---------|
| `exchange` | "okx" | 重新建立WebSocket连接，切换交易所适配器 | 重启 |
| `mode` | "paper" | 激活实时执行器或模拟执行器 | 重启 |
| `redis_url` | None | 重新初始化Redis连接、StateManager | 重启 |
| `api_key` (OKX等) | None | 交易所身份验证 | 重启 |
| `webhook_secret` | None | 入站消息验证 | 重启 |
| `telegram_token` | None | 告警通知渠道 | 重启 |

**访问控制**: 不对外暴露API；仅DevOps/运维可修改环境变量并重启。

---

#### 第2层：运行时配置（支持热加载）

这些参数**实时生效**，无需重启。所有风控和策略参数都放在这一层。

##### 2.1 风控参数

存储键格式：`config:{exchange}:risk`（Redis Hash）

```
# 当前硬编码位置 → 迁移到 Redis

R1_DAILY_LOSS_LIMIT              = -0.05        # ztrade/risk/rules/r1_daily_loss.py:16
                                                # 改为: redis.hget("config:okx:risk", "r1_limit")

R2_SINGLE_RISK_LIMIT             = 0.02         # ztrade/risk/rules/r2_single_risk.py:19
                                                # 改为: redis.hget("config:okx:risk", "r2_limit")

R3_SYMBOL_POSITION_LIMIT         = 0.30         # ztrade/risk/rules/r3_symbol_position.py
                                                # 改为: redis.hget("config:okx:risk", "r3_limit")

R4_SYMBOL_DAILY_LOSS_LIMIT       = -0.03        # ztrade/risk/rules/r4_symbol_daily_loss.py
                                                # 改为: redis.hget("config:okx:risk", "r4_limit")

R5_MARGIN_USAGE_LIMIT            = 0.80         # ztrade/risk/rules/r5_margin.py
                                                # 改为: redis.hget("config:okx:risk", "r5_limit")

R6_SAME_DIRECTION_LIMIT          = 0.50         # ztrade/risk/rules/r6_same_direction.py
                                                # 改为: redis.hget("config:okx:risk", "r6_limit")

R7_MAX_LEVERAGE                  = 10           # ztrade/risk/rules/r7_leverage.py:17
                                                # 改为: redis.hget("config:okx:risk", "r7_max_leverage")

R8_LIQUIDATION_DISTANCE_ALERT    = 0.20         # ztrade/risk/rules/r8_liquidation.py
                                                # 改为: redis.hget("config:okx:risk", "r8_distance")

MIN_EFFECTIVE_VALUE_USDT         = 100          # ztrade/risk/risk_engine.py:55
                                                # 改为: redis.hget("config:okx:risk", "min_value")

DEFAULT_LEVERAGE                 = 10           # ztrade/risk/risk_engine.py:58
                                                # 改为: redis.hget("config:okx:risk", "default_leverage")
```

**Redis 存储示例**：
```
HSET config:okx:risk \
  r1_limit "-0.05" \
  r2_limit "0.02" \
  r3_limit "0.30" \
  r4_limit "-0.03" \
  r5_limit "0.80" \
  r6_limit "0.50" \
  r7_max_leverage "10" \
  r8_distance "0.20" \
  min_value "100" \
  default_leverage "10"
```

##### 2.2 策略参数

存储键格式：`config:{exchange}:strategy:{strategy_id}`（Redis Hash）

```
# 示例：某套利策略的参数
HSET config:okx:strategy:arb_v1 \
  ma_period "20" \
  ma_threshold "0.02" \
  stop_loss_pct "0.01" \
  take_profit_pct "0.03" \
  enabled "true"

# 示例：某趋势策略的参数
HSET config:okx:strategy:trend_v2 \
  sma_fast "12" \
  sma_slow "26" \
  volume_threshold "100000" \
  enabled "true"
```

##### 2.3 交易所配置

存储键格式：`config:{exchange}:exchange`（Redis Hash）

```
HSET config:okx:exchange \
  default_leverage "10" \
  max_position_size "1000000" \
  maker_fee "0.0002" \
  taker_fee "0.0005" \
  min_notional "100"
```

---

#### 第3层：临时覆盖（会话级，有TTL）

存储键格式：`override:{exchange}:{path}` 或 `override:{exchange}:rule:{rule_id}`

**使用场景**：
- 紧急风控：`SET override:okx:rule:r1:enabled "false" EX 3600`（禁用1小时）
- A/B测试：对部分信号使用不同参数
- 故障转移：快速临时调整而不修改永久配置

**TTL策略**：
- 最小 60 秒（防止误操作被锁定）
- 最大 86400 秒（24小时，防止被遗忘）
- 默认 3600 秒（1小时）
- 覆盖可以提前撤销（DELETE 键）

---

### 1.3 配置读取优先级

当 RiskEngine/SignalEngine 需要某个参数时，**按以下优先级读取**：

```python
def get_param(exchange: str, param_name: str, default_value):
    """获取参数，按优先级读取。"""

    # 优先级 1：临时覆盖（最高优先级）
    override_key = f"override:{exchange}:{param_name}"
    override_val = redis.get(override_key)
    if override_val is not None:
        logger.info(f"Using override for {param_name}: {override_val}")
        return parse_value(override_val)

    # 优先级 2：运行时配置
    config_key = f"config:{exchange}:..."
    config_val = redis.hget(config_key, param_name)
    if config_val is not None:
        return parse_value(config_val)

    # 优先级 3：内存硬编码（后备）
    return default_value
```

---

## 2. 存储与同步方案

### 2.1 Redis Hash 存储设计

所有配置存储为 Redis Hash，结构如下：

```
Redis 键空间 (namespace: config:{exchange}:*)

├── config:okx:risk              # 风控规则参数
│   ├── r1_limit: "-0.05"
│   ├── r2_limit: "0.02"
│   ├── ... (所有R1~R8参数)
│   └── schema_version: "1.0"    # 配置版本，用于迁移
│
├── config:okx:strategy:arb_v1   # 策略#1参数
│   ├── ma_period: "20"
│   ├── enabled: "true"
│   └── schema_version: "1.0"
│
├── config:okx:strategy:trend_v2 # 策略#2参数
│   ├── sma_fast: "12"
│   └── schema_version: "1.0"
│
└── config:okx:exchange          # 交易所配置
    ├── max_position: "1000000"
    └── schema_version: "1.0"
```

### 2.2 配置原子性保证

#### 问题：并发修改导致数据不一致

当客户端修改配置时，RiskEngine 可能同时读取，导致：
- 部分字段更新，部分未更新（撕裂读）
- 新参数被读取，但依赖的参数还是旧值

#### 解决方案：版本化配置 + 事务

```python
class ConfigManager:
    def update_risk_config(self, exchange: str, updates: dict) -> bool:
        """
        原子地更新风控参数。

        步骤：
        1. 记录当前配置版本
        2. 验证新参数的有效性
        3. 在 Redis 事务中：
           - 检查版本未变
           - 更新所有参数
           - 增加版本号
           - 记录变更历史
        """

        config_key = f"config:{exchange}:risk"
        history_key = f"history:{exchange}:risk"

        with redis.pipeline(transaction=True) as pipe:
            while True:
                try:
                    pipe.watch(config_key)

                    # 读取当前版本
                    current_version = int(pipe.hget(config_key, "version") or 0)

                    # 构建更新
                    update_dict = updates.copy()
                    update_dict["version"] = str(current_version + 1)
                    update_dict["updated_at"] = int(time.time() * 1000)

                    # 事务内更新
                    pipe.multi()
                    pipe.hset(config_key, mapping=update_dict)
                    pipe.lpush(history_key, json.dumps({
                        "version": current_version + 1,
                        "changes": updates,
                        "ts": int(time.time() * 1000),
                        "user": "admin",  # 从请求上下文获取
                    }))
                    pipe.execute()

                    return True

                except redis.WatchError:
                    # 版本冲突，重试
                    continue
```

#### 读取端：配置版本缓存

```python
class ConfigCache:
    def __init__(self, redis: Redis, exchange: str):
        self.redis = redis
        self.exchange = exchange
        self._version = -1
        self._cached_config = {}

    def get_risk_config(self) -> dict:
        """
        读取配置，并检查版本是否变更。
        如果版本变了，重新加载所有参数。
        """
        config_key = f"config:{self.exchange}:risk"
        current_version = int(self.redis.hget(config_key, "version") or 0)

        if current_version != self._version:
            # 版本变了，重新加载整个配置
            self._cached_config = dict(self.redis.hgetall(config_key))
            self._version = current_version
            logger.info(f"Config reloaded: version {self._version}")

        return self._cached_config
```

### 2.3 服务重启后恢复配置

#### 问题：TradingNode 启动时，参数还没从 Redis 读取

#### 解决方案：异步初始化 + 默认值

```python
class RiskEngine:
    def __init__(self, ...):
        # ...初始化规则对象，使用硬编码默认值
        self._r1 = R1DailyLoss(limit=Decimal("-0.05"))
        self._config_cache = None
        self._config_ready = threading.Event()

    def initialize_config_from_redis(self, exchange: str, redis_client):
        """
        在 Stage 2-3 时调用，从 Redis 加载参数。
        如果 Redis 不可用或参数不存在，继续使用默认值。
        """
        try:
            config = ConfigCache(redis_client, exchange)
            risk_config = config.get_risk_config()

            # 更新规则参数
            if "r1_limit" in risk_config:
                self._r1._limit = Decimal(risk_config["r1_limit"])
            if "r2_limit" in risk_config:
                self._r2._limit = Decimal(risk_config["r2_limit"])
            # ... 更新其他规则

            self._config_cache = config
            self._config_ready.set()
            logger.info("RiskEngine config loaded from Redis")
        except Exception:
            logger.warning("Failed to load config from Redis, using defaults", exc_info=True)
            self._config_ready.set()
```

### 2.4 配置变更历史记录

#### 存储结构

每次更新都记录到 Redis List（用作审计日志）：

```
Key: history:{exchange}:risk
Type: Redis List (FIFO，最新在头部)

示例数据：
{
  "version": 42,
  "timestamp": 1708610400000,
  "user_id": "admin_001",
  "user_name": "Alice (admin)",
  "action": "update",
  "changes": {
    "r1_limit": {
      "old": "-0.05",
      "new": "-0.03"
    },
    "r7_max_leverage": {
      "old": "10",
      "new": "8"
    }
  },
  "ip_address": "192.168.1.100",
  "api_endpoint": "PUT /api/v1/config/risk",
  "status": "success"
}
```

#### 历史记录保留策略

- **最大条数**: 10,000 条（LRANGE + LTRIM 维护）
- **TTL**: 90 天（可配置）
- **备份**: 定期导出到 PostgreSQL 或 MongoDB，用于长期审计

---

## 3. API 设计

所有 API 需要认证（通过 `verify_api_key` 中间件）。

### 3.1 权限模型

| 权限级别 | 能做什么 | 用途 |
|---------|--------|------|
| `admin` | 修改所有配置，查看历史 | 系统管理员 |
| `risk_manager` | 修改风控参数，查看历史 | 风险管理员 |
| `risk_controller` | 临时覆盖规则（TTL模式），查看当前配置 | 自动风控系统 |
| `strategy_manager` | 修改策略参数 | 策略开发人员 |
| `viewer` | 只读所有配置 | 监控/报警系统 |

### 3.2 API 端点列表

#### 路由文件: `ztrade/webapi/routes/config.py`（新建）

```python
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel, Field, validator
from typing import Optional, List, Dict
from decimal import Decimal
from datetime import datetime

router = APIRouter(prefix="/config", tags=["config"])

# ============================================================================
# 数据模型
# ============================================================================

class RiskRuleParam(BaseModel):
    """单个风控规则参数。"""
    rule_id: str            # "R1", "R2", etc.
    limit: float            # 限制值
    enabled: bool = True    # 是否启用此规则
    description: str        # 规则说明

class RiskConfigUpdate(BaseModel):
    """更新风控配置的请求。"""
    r1_limit: Optional[float] = Field(None, ge=-1.0, le=0, description="日亏损限制，范围 [-1.0, 0]")
    r2_limit: Optional[float] = Field(None, ge=0.001, le=0.5, description="单笔风险限制，范围 [0.001, 0.5]")
    r3_limit: Optional[float] = Field(None, ge=0.05, le=1.0, description="单品种敞口，范围 [0.05, 1.0]")
    r4_limit: Optional[float] = Field(None, ge=-1.0, le=0, description="品种日亏损，范围 [-1.0, 0]")
    r5_limit: Optional[float] = Field(None, ge=0.1, le=1.0, description="总保证金占用，范围 [0.1, 1.0]")
    r6_limit: Optional[float] = Field(None, ge=0.1, le=1.0, description="同向敞口，范围 [0.1, 1.0]")
    r7_max_leverage: Optional[int] = Field(None, ge=1, le=100, description="最大杠杆，范围 [1, 100]")
    r8_distance: Optional[float] = Field(None, ge=0.01, le=1.0, description="爆仓预警距离，范围 [0.01, 1.0]")
    min_value: Optional[float] = Field(None, ge=10, le=10000, description="最小订单价值")

    @validator("r1_limit", "r4_limit")
    def validate_loss_limit(cls, v):
        """亏损限制必须为负数。"""
        if v is not None and v > 0:
            raise ValueError("Loss limit must be negative")
        return v

class RiskConfigResponse(BaseModel):
    """返回当前风控配置。"""
    exchange: str
    version: int
    timestamp: datetime
    params: Dict[str, float]
    status: str = "active"

class StrategyParamUpdate(BaseModel):
    """更新策略参数的请求。"""
    params: Dict[str, str]  # 策略相关的键值对
    enabled: bool = True

class ConfigHistory(BaseModel):
    """配置变更历史项。"""
    version: int
    timestamp: datetime
    user_id: str
    user_name: str
    action: str  # "create", "update", "delete"
    changes: Dict[str, Dict[str, str]]  # {"param": {"old": "val1", "new": "val2"}}
    status: str  # "success", "failed"

class TemporaryOverride(BaseModel):
    """临时覆盖配置。"""
    rule_id: str  # "R1", "R2", etc.
    override_value: Optional[str] = None
    enabled: bool = False
    ttl_seconds: int = Field(3600, ge=60, le=86400, description="有效期，范围 [60, 86400]秒")

# ============================================================================
# GET 端点：读取配置
# ============================================================================

@router.get("/risk/{exchange}", response_model=RiskConfigResponse)
def get_risk_config(exchange: str, current_user=Depends(verify_api_key)):
    """获取当前风控参数。

    权限: viewer, risk_manager, admin
    """
    config_mgr = ConfigManager(redis_client, exchange)
    try:
        cfg = config_mgr.get_risk_config()
        return RiskConfigResponse(
            exchange=exchange,
            version=cfg.get("version", 0),
            timestamp=datetime.fromtimestamp(cfg.get("updated_at", 0) / 1000),
            params=cfg
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/strategy/{exchange}/{strategy_id}", response_model=Dict)
def get_strategy_config(exchange: str, strategy_id: str, current_user=Depends(verify_api_key)):
    """获取某个策略的参数。

    权限: viewer, strategy_manager, admin
    """
    config_mgr = ConfigManager(redis_client, exchange)
    try:
        cfg = config_mgr.get_strategy_config(strategy_id)
        return cfg or {}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/history/{exchange}/risk", response_model=List[ConfigHistory])
def get_risk_config_history(
    exchange: str,
    limit: int = 50,
    current_user=Depends(verify_api_key)
):
    """获取风控参数变更历史。

    权限: risk_manager, admin
    """
    config_mgr = ConfigManager(redis_client, exchange)
    try:
        history = config_mgr.get_history("risk", limit=limit)
        return [ConfigHistory(**h) for h in history]
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ============================================================================
# PUT 端点：修改配置
# ============================================================================

@router.put("/risk/{exchange}", response_model=Dict)
def update_risk_config(
    exchange: str,
    updates: RiskConfigUpdate,
    current_user=Depends(verify_api_key)
):
    """更新风控参数（热加载，立即生效）。

    权限: risk_manager, admin

    流程：
    1. 验证参数有效性
    2. 在 Redis 事务中原子地更新
    3. 记录变更历史
    4. 返回新配置版本

    示例请求：
        PUT /api/v1/config/risk/okx
        {
          "r1_limit": -0.03,
          "r7_max_leverage": 8,
          "min_value": 150
        }
    """

    # 权限检查
    if current_user.role not in ["risk_manager", "admin"]:
        raise HTTPException(status_code=403, detail="Insufficient permissions")

    config_mgr = ConfigManager(redis_client, exchange)

    # 过滤出非 None 的字段
    change_dict = {k: v for k, v in updates.dict().items() if v is not None}

    if not change_dict:
        raise HTTPException(status_code=400, detail="No parameters to update")

    try:
        new_version = config_mgr.update_risk_config(
            updates=change_dict,
            user_id=current_user.user_id,
            user_name=current_user.name,
            ip_address=request.client.host
        )

        logger.info(f"Risk config updated for {exchange}: {change_dict}")

        return {
            "status": "success",
            "message": "Risk config updated successfully",
            "version": new_version,
            "changes": change_dict,
            "effective_immediately": True
        }

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.put("/strategy/{exchange}/{strategy_id}")
def update_strategy_config(
    exchange: str,
    strategy_id: str,
    updates: StrategyParamUpdate,
    current_user=Depends(verify_api_key)
):
    """更新策略参数（热加载）。

    权限: strategy_manager, admin
    """

    if current_user.role not in ["strategy_manager", "admin"]:
        raise HTTPException(status_code=403, detail="Insufficient permissions")

    config_mgr = ConfigManager(redis_client, exchange)

    try:
        new_version = config_mgr.update_strategy_config(
            strategy_id=strategy_id,
            updates=updates.params,
            user_id=current_user.user_id,
            user_name=current_user.name
        )

        logger.info(f"Strategy {strategy_id} config updated: {updates.params}")

        return {
            "status": "success",
            "message": f"Strategy {strategy_id} config updated",
            "version": new_version,
            "effective_immediately": True
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# ============================================================================
# 临时覆盖：高优先级、带 TTL
# ============================================================================

@router.post("/override/{exchange}")
def set_temporary_override(
    exchange: str,
    override: TemporaryOverride,
    current_user=Depends(verify_api_key)
):
    """设置临时参数覆盖（带 TTL）。

    权限: risk_controller, admin（仅限自动系统使用）

    用途：
    - 紧急风控：临时禁用某个规则
    - 故障转移：快速调整参数
    - A/B 测试：对部分请求使用不同参数

    示例：紧急禁用日亏损规则 1 小时
        POST /api/v1/config/override/okx
        {
          "rule_id": "R1",
          "override_value": "disabled",
          "enabled": true,
          "ttl_seconds": 3600
        }
    """

    if current_user.role not in ["risk_controller", "admin"]:
        raise HTTPException(status_code=403, detail="Only risk_controller/admin can set overrides")

    config_mgr = ConfigManager(redis_client, exchange)

    try:
        config_mgr.set_override(
            rule_id=override.rule_id,
            value=override.override_value,
            ttl_seconds=override.ttl_seconds,
            user_id=current_user.user_id
        )

        logger.warning(f"Override set for {exchange}:{override.rule_id}, TTL={override.ttl_seconds}s")

        return {
            "status": "success",
            "message": f"Override set for {override.rule_id}",
            "expires_in_seconds": override.ttl_seconds
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/override/{exchange}/{rule_id}")
def remove_temporary_override(
    exchange: str,
    rule_id: str,
    current_user=Depends(verify_api_key)
):
    """删除临时覆盖（提前撤销）。

    权限: risk_controller, admin
    """

    if current_user.role not in ["risk_controller", "admin"]:
        raise HTTPException(status_code=403, detail="Insufficient permissions")

    config_mgr = ConfigManager(redis_client, exchange)

    try:
        config_mgr.remove_override(rule_id)

        logger.info(f"Override removed for {exchange}:{rule_id}")

        return {
            "status": "success",
            "message": f"Override removed for {rule_id}"
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/override/{exchange}")
def get_active_overrides(exchange: str, current_user=Depends(verify_api_key)):
    """查看所有活跃的临时覆盖。"""
    config_mgr = ConfigManager(redis_client, exchange)

    try:
        overrides = config_mgr.get_active_overrides()
        return {
            "exchange": exchange,
            "overrides": overrides,
            "count": len(overrides)
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
```

---

## 4. RiskEngine 改造方案

### 4.1 当前问题分析

**现在**：规则的阈值都硬编码在规则类的构造函数中：

```python
# ztrade/risk/risk_engine.py:96-103
self._r1 = R1DailyLoss()                    # 使用默认 limit=-0.05
self._r2 = R2SingleRisk()                   # 使用默认 limit=0.02
self._r3 = R3SymbolPosition()               # ...
# ...
```

**问题**：
1. 修改参数需要改代码 → 需要重启
2. 不同交易所可能需要不同参数，但代码是共享的
3. 没有历史记录
4. 没有权限控制

### 4.2 改造设计

#### 步骤 1：在 RiskEngine 中注入 ConfigManager

```python
class RiskEngine:
    def __init__(
        self,
        clock: IClock,
        bus: IMessageBus,
        cache: Cache,
        sizer: Optional[PositionSizer] = None,
        config_manager: Optional['ConfigManager'] = None,  # 新参数
        exchange: str = "okx",
    ) -> None:
        self._clock = clock
        self._bus = bus
        self._cache = cache
        self._sizer = sizer or PositionSizer()
        self._exchange = exchange
        self._config_manager = config_manager

        # 初始化规则对象（先用默认值）
        self._initialize_rules_from_config()

        # 订阅配置变更事件
        if config_manager:
            self._bus.subscribe("events.config.updated", self._on_config_updated)

    def _initialize_rules_from_config(self):
        """从配置管理器读取参数，初始化规则对象。"""
        if self._config_manager:
            risk_config = self._config_manager.get_risk_config()
        else:
            risk_config = {}

        # 使用配置或默认值
        self._r1 = R1DailyLoss(
            limit=Decimal(risk_config.get("r1_limit", "-0.05"))
        )
        self._r2 = R2SingleRisk(
            limit=Decimal(risk_config.get("r2_limit", "0.02"))
        )
        # ... 其他规则

        logger.info(f"Rules initialized with config: {risk_config}")

    def _on_config_updated(self, event):
        """配置变更事件处理——重新初始化规则。"""
        if event.config_type == "risk":
            logger.info("Risk config updated, re-initializing rules")
            self._initialize_rules_from_config()
```

#### 步骤 2：修改规则类，支持外部配置参数传入

**当前代码**（R1DailyLoss）：
```python
class R1DailyLoss(BaseRule):
    rule_id = "R1"

    def __init__(self, limit: Decimal = Decimal("0.05")) -> None:
        self._limit = limit  # 硬编码或通过参数覆盖
```

**改造后**（支持热加载）：
```python
class R1DailyLoss(BaseRule):
    rule_id = "R1"
    DEFAULT_LIMIT = Decimal("0.05")

    def __init__(self, limit: Optional[Decimal] = None) -> None:
        self._limit = limit or self.DEFAULT_LIMIT

    def update_limit(self, new_limit: Decimal) -> None:
        """热加载新参数。"""
        if new_limit <= 0 or new_limit >= 1:
            raise ValueError(f"Invalid limit {new_limit}")
        self._limit = new_limit
```

**所有规则都加上 `update_*()` 方法**：
```python
class R2SingleRisk(BaseRule):
    def update_limit(self, new_limit: Decimal) -> None:
        if not (Decimal("0.001") <= new_limit <= Decimal("0.5")):
            raise ValueError(f"Invalid limit {new_limit}")
        self._limit = new_limit

class R7Leverage(BaseRule):
    def update_max_leverage(self, new_leverage: int) -> None:
        if not (1 <= new_leverage <= 100):
            raise ValueError(f"Invalid leverage {new_leverage}")
        self._max_leverage = new_leverage
```

#### 步骤 3：参数变更时，安全更新规则对象

```python
def _on_config_updated(self, event: ConfigUpdateEvent):
    """
    配置更新事件处理。

    注意：这发生在信号评估的外部，不会影响当前正在处理的信号。
    下一个信号评估时，将使用新参数。
    """

    try:
        changes = event.changes  # {"r1_limit": "-0.03", ...}

        if "r1_limit" in changes:
            self._r1.update_limit(Decimal(changes["r1_limit"]))

        if "r2_limit" in changes:
            self._r2.update_limit(Decimal(changes["r2_limit"]))

        if "r7_max_leverage" in changes:
            self._r7.update_max_leverage(int(changes["r7_max_leverage"]))

        # ... 更新其他参数

        logger.info(f"RiskEngine rules updated: {changes}")

        # 发布规则更新事件（用于监控/告警）
        self._bus.publish("events.risk.rules_updated", {
            "exchange": self._exchange,
            "changes": changes,
            "ts_event": self._clock.timestamp_ms(),
        })

    except Exception as e:
        logger.error(f"Failed to update rules: {e}", exc_info=True)
        # 失败时回滚？还是使用旧参数？
        # 建议：保留旧参数，记录错误，管理员需要修复
```

#### 步骤 4：参数校验

每个规则的参数必须有**范围检查**，防止危险配置：

```python
class RiskParameterValidator:
    """中央参数校验器，防止危险配置。"""

    CONSTRAINTS = {
        "r1_limit": {"type": "float", "min": -1.0, "max": 0, "description": "日亏损限制"},
        "r2_limit": {"type": "float", "min": 0.001, "max": 0.5, "description": "单笔风险"},
        "r3_limit": {"type": "float", "min": 0.05, "max": 1.0, "description": "单品种敞口"},
        "r7_max_leverage": {"type": "int", "min": 1, "max": 100, "description": "最大杠杆"},
        # ...
    }

    @staticmethod
    def validate(param_name: str, value) -> bool:
        """验证参数是否在允许范围内。"""
        if param_name not in RiskParameterValidator.CONSTRAINTS:
            raise KeyError(f"Unknown parameter: {param_name}")

        constraint = RiskParameterValidator.CONSTRAINTS[param_name]

        if constraint["type"] == "float":
            value = float(value)
        elif constraint["type"] == "int":
            value = int(value)

        if not (constraint["min"] <= value <= constraint["max"]):
            raise ValueError(
                f"{param_name} must be between {constraint['min']} and {constraint['max']}, "
                f"got {value}"
            )

        return True
```

### 4.3 信号评估流程（不影响正在处理的信号）

**核心原则**：参数变更发生在信号处理的**外部**，读取时用最新参数，但不影响当前正在处理的信号。

```
┌──────────────────────────────────────────┐
│ 配置管理员更新参数                       │
│ PUT /api/v1/config/risk/okx              │
└──────────────────────────────────────────┘
              ↓
┌──────────────────────────────────────────┐
│ Redis 事务更新：                         │
│  - 更新 config:okx:risk Hash             │
│  - 增加版本号                            │
│  - 记录变更历史                          │
└──────────────────────────────────────────┘
              ↓
┌──────────────────────────────────────────┐
│ MessageBus 发布:                         │
│  events.config.updated                   │
│  (config_type="risk", changes={...})     │
└──────────────────────────────────────────┘
              ↓
┌──────────────────────────────────────────┐
│ RiskEngine._on_config_updated()          │
│ 更新规则对象的参数                       │
│ (不加锁，因为 Python GIL)                │
└──────────────────────────────────────────┘
              ↓
┌──────────────────────────────────────────┐
│ 下一个 SignalEvent 到达                  │
│ engine.evaluate(event)                   │
│ → 使用新参数评估                         │
└──────────────────────────────────────────┘

同时进行的信号评估：
┌──────────────────────────────────────────┐
│ 信号线程：正在调用 self._r1.check(qty, ctx) │
│ → 使用当前规则对象的参数 (旧或新，不确定) │
│ → 但结果正确，因为是单个规则的原子操作   │
└──────────────────────────────────────────┘
```

**时间线示例**：

```
T=0.00s  Signal-1 到达  → evaluate(Signal-1)
T=0.10s  update_risk_config(r1_limit=-0.03)
T=0.15s  RiskEngine._on_config_updated()  → self._r1._limit = -0.03
T=0.20s  Signal-1 结束  → 使用旧参数 (-0.05) ✓ 正确
T=0.30s  Signal-2 到达  → evaluate(Signal-2)
T=0.35s  Signal-2 结束  → 使用新参数 (-0.03) ✓ 正确
```

---

## 5. 安全与风控

### 5.1 参数修改权限模型

```
┌─────────────────────────────────────────────────────────────┐
│ API 请求                                                   │
│ PUT /api/v1/config/risk/okx                                │
│ Header: Authorization: Bearer $API_KEY                     │
└─────────────────────────────────────────────────────────────┘
              ↓
┌─────────────────────────────────────────────────────────────┐
│ 认证 & 权限检查                                             │
│ verify_api_key(token) → User{role, user_id, ...}          │
│                                                             │
│ 允许的角色:                                                 │
│  - admin          → 无限制                                 │
│  - risk_manager   → 仅可修改风控参数                        │
│  - strategy_mgr   → 仅可修改策略参数                        │
│  - risk_ctrl      → 仅可使用临时覆盖 (TTL)                 │
└─────────────────────────────────────────────────────────────┘
              ↓
┌─────────────────────────────────────────────────────────────┐
│ 参数检查                                                    │
│ RiskParameterValidator.validate(param_name, value)         │
│ → ValueError if out of bounds                              │
└─────────────────────────────────────────────────────────────┘
              ↓
┌─────────────────────────────────────────────────────────────┐
│ （可选）修改确认步骤                                        │
│ 对于危险参数（r7_max_leverage, r1_limit）:                │
│  - 要求双重确认或 OTP                                      │
│  - 或触发告警给管理员                                      │
└─────────────────────────────────────────────────────────────┘
              ↓
┌─────────────────────────────────────────────────────────────┐
│ Redis 事务                                                  │
│ WATCH config:okx:risk                                      │
│ MULTI / HSET / LPUSH / EXEC                                │
└─────────────────────────────────────────────────────────────┘
              ↓
┌─────────────────────────────────────────────────────────────┐
│ 审计日志                                                    │
│ LPUSH history:okx:risk {                                   │
│   "user": "alice@acme.com",                                │
│   "action": "update",                                       │
│   "changes": {...},                                         │
│   "ts": 1708610400000,                                      │
│   "ip": "192.168.1.100",                                    │
│   "status": "success"                                       │
│ }                                                           │
└─────────────────────────────────────────────────────────────┘
```

### 5.2 危险参数保护

某些参数如果设置不当，会导致巨大风险：

| 参数 | 危险场景 | 保护措施 |
|------|--------|--------|
| `r7_max_leverage` | 设为 100 → 单笔亏损可能 100 倍 | 范围限制 [1, 100]，超过 50 需要确认 |
| `r1_limit` | 设为 0 → 日亏损立即熔断 | 范围限制 [-1.0, 0]，改动>50%需确认 |
| `r5_limit` | 设为 0.9 → 使用保证金90% → 爆仓风险 | 范围限制 [0.1, 1.0]，>0.85 需确认 |

**确认流程**：

```python
class RiskParameterValidator:
    DANGEROUS_CHANGES = {
        "r7_max_leverage": 50,  # > 50 需要确认
        "r1_limit": 0.25,       # 变化 > 25% 需要确认
        "r5_limit": 0.85,       # > 85% 需要确认
    }

    @staticmethod
    def requires_confirmation(current_value, new_value) -> bool:
        """判断参数变更是否需要双重确认。"""
        # 如果是首次设置（current_value 为空），不需要确认
        if current_value is None:
            return False

        # 计算变化百分比
        change_pct = abs(new_value - current_value) / abs(current_value)

        if change_pct > 0.5:  # 变化 > 50%
            return True

        # 检查绝对值是否超过危险阈值
        for param, threshold in RiskParameterValidator.DANGEROUS_CHANGES.items():
            if abs(new_value) > threshold:
                return True

        return False
```

### 5.3 防止误操作：修改前确认

```python
@router.put("/risk/{exchange}", response_model=Dict)
def update_risk_config(
    exchange: str,
    updates: RiskConfigUpdate,
    confirm_token: Optional[str] = Header(None),
    current_user=Depends(verify_api_key)
):
    """
    更新风控参数（需要确认）。

    对于危险参数修改，需要提供确认令牌。
    """

    config_mgr = ConfigManager(redis_client, exchange)
    current_config = config_mgr.get_risk_config()

    # 检查是否有危险修改
    dangerous_changes = {}
    for key, new_value in updates.dict().items():
        if new_value is None:
            continue

        current_value = current_config.get(key)
        if RiskParameterValidator.requires_confirmation(current_value, new_value):
            dangerous_changes[key] = {
                "current": current_value,
                "new": new_value
            }

    if dangerous_changes:
        if not confirm_token:
            # 返回确认请求
            challenge_token = generate_confirmation_token(dangerous_changes)
            return {
                "status": "require_confirmation",
                "challenge_token": challenge_token,
                "dangerous_changes": dangerous_changes,
                "message": "Please confirm these dangerous changes"
            }
        else:
            # 验证确认令牌
            if not verify_confirmation_token(confirm_token, dangerous_changes):
                raise HTTPException(status_code=401, detail="Invalid confirmation token")

    # 执行更新
    try:
        new_version = config_mgr.update_risk_config(updates=change_dict, ...)
        return {"status": "success", "version": new_version}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
```

### 5.4 临时覆盖的限制

临时覆盖（第3层配置）主要用于**自动风控系统**快速响应突发情况，但有以下限制：

1. **仅 risk_controller 和 admin 可用**
2. **必须设置 TTL**（最小 60 秒，最大 24 小时）
3. **每个规则同时最多一个活跃覆盖**
4. **修改立即记录到审计日志**

```python
def set_override(exchange: str, rule_id: str, value, ttl_seconds: int):
    """设置临时覆盖。"""

    # 验证 TTL
    if not (60 <= ttl_seconds <= 86400):
        raise ValueError(f"TTL must be between 60 and 86400 seconds, got {ttl_seconds}")

    # 检查是否已有活跃覆盖
    override_key = f"override:{exchange}:{rule_id}"
    if redis.exists(override_key):
        logger.warning(f"Override for {rule_id} already exists, replacing")

    # 设置覆盖（带 TTL）
    redis.setex(override_key, ttl_seconds, value)

    # 审计日志
    log_override_change(
        exchange=exchange,
        rule_id=rule_id,
        action="set",
        value=value,
        ttl=ttl_seconds,
        user_id=current_user.user_id
    )

    # 触发告警
    alert_override_set(exchange, rule_id, ttl_seconds)
```

---

## 6. 实现优先级与工作量估计

### 6.1 最小可用版本（MVP）

**目标**：实现基本的热加载能力，允许管理员通过 API 修改风控参数，无需重启。

**范围**（需修改文件）：

1. **新建文件**（2个）
   - `ztrade/core/config_manager.py` — 配置管理核心类（~300 行）
   - `ztrade/webapi/routes/config.py` — 配置 API 路由（~400 行）

2. **修改现有文件**（5个）
   - `ztrade/risk/risk_engine.py` — 注入 ConfigManager，订阅配置变更事件（+50 行）
   - `ztrade/risk/rules/*.py` — 所有规则加 `update_*()` 方法（每个规则 +10 行）
   - `ztrade/trading_node/node.py` — Stage 2 中初始化 ConfigManager（+20 行）
   - `ztrade/webapi/app.py` — 注册 config router（+2 行）
   - `ztrade/webapi/auth.py` — 支持权限检查（如已有则 +20 行）

**工作量**：
- ConfigManager 实现：4-6 小时
- API 路由实现：4-6 小时
- 规则修改：2-3 小时
- 集成测试：3-4 小时
- **小计：13-19 小时**

**代码行数**：
- 新增：~800 行
- 修改：~150 行
- 总计：~950 行

---

### 6.2 完整版（含审计、权限、确认）

在 MVP 基础上增加：

1. **新建文件**（4个）
   - `ztrade/core/config_validator.py` — 参数验证（~200 行）
   - `ztrade/core/audit_log.py` — 审计日志（~200 行）
   - `ztrade/webapi/auth.py` — 权限模型和用户认证（~300 行，如果不存在）
   - `ztrade/webapi/confirmation.py` — 双重确认流程（~150 行）

2. **修改现有文件**（增量）
   - `ztrade/webapi/routes/config.py` — 加入确认流程、权限检查（+200 行）
   - `ztrade/core/config_manager.py` — 加入验证、审计日志（+150 行）

3. **数据库**（可选）
   - 创建 `audit_log` 表用于长期存储（PostgreSQL）
   - 定期导出 Redis 历史数据到 DB

**额外工作量**：
- 验证器：2 小时
- 审计日志：2 小时
- 权限/认证：3 小时
- 确认流程：2 小时
- 数据库集成：2 小时
- 测试和文档：3 小时
- **小计：14-16 小时**

**累计工作量**：约 30-35 小时

---

### 6.3 功能对比表

| 功能 | MVP | 完整版 | 说明 |
|------|-----|--------|------|
| 热加载风控参数 | ✓ | ✓ | 支持无需重启修改 R1~R8 阈值 |
| 热加载策略参数 | ✓ | ✓ | 支持修改策略相关参数 |
| API 读取配置 | ✓ | ✓ | GET /api/v1/config/risk/{exchange} |
| API 修改配置 | ✓ | ✓ | PUT /api/v1/config/risk/{exchange} |
| 参数验证 | 基础 | ✓ | 范围检查、防止危险值 |
| 权限控制 | - | ✓ | role-based 访问控制 |
| 修改确认 | - | ✓ | 对危险参数需要 OTP/二次确认 |
| 变更历史 | - | ✓ | 记录谁改了什么，何时改的 |
| 审计日志 | - | ✓ | 导出到数据库，长期保存 |
| 临时覆盖 | - | ✓ | 紧急情况下的快速调整 (TTL) |
| 自动告警 | - | 可选 | 参数变更时通知管理员 |

---

## 7. 实现路线图

### Phase 1：基础架构（优先级：高）
1. 创建 `ConfigManager` 类，支持从 Redis 读写配置
2. 创建 `config` API 路由，支持 GET/PUT 配置
3. 修改 RiskEngine 和所有规则类，支持参数注入和热加载
4. 集成测试，验证参数修改是否立即生效

**产出**：MVP 版本，可用于生产前测试

**时间**：1-2 周

---

### Phase 2：安全加固（优先级：中）
1. 实现参数验证器，防止危险配置
2. 实现权限模型和 API 认证
3. 实现修改确认流程
4. 实现审计日志（Redis + PostgreSQL）

**产出**：完整版本，可用于生产

**时间**：2-3 周

---

### Phase 3：监控与运维（优先级：低）
1. 构建配置变更监控面板（Admin UI）
2. 配置变更告警（邮件/Telegram）
3. 配置版本回滚工具
4. 文档和培训

**产出**：完全可用的生产系统

**时间**：1-2 周

---

## 8. 依赖关系与风险

### 8.1 技术依赖

- **Redis**：必须（用于存储和同步配置）
- **Pydantic**：已有（用于数据验证）
- **FastAPI**：已有（用于 API 路由）
- **PostgreSQL/MongoDB**（可选）：用于审计日志长期存储

### 8.2 可能的风险

| 风险 | 影响 | 缓解策略 |
|------|------|--------|
| Redis 不可用 | 参数修改失败，但仍可用默认值 | 使用默认值后备，告警通知 |
| 配置版本冲突 | 并发修改导致数据不一致 | 乐观锁 + WATCH/MULTI |
| 危险参数被误设 | 可能导致爆仓或风控失效 | 参数范围限制 + 双重确认 |
| 历史数据丢失 | 审计跟踪丢失 | 定期备份到 DB，设置 Redis 持久化 |
| 权限绕过 | 非授权用户修改参数 | API Key 验证 + role-based ACL |

---

## 9. API 示例

### 9.1 读取当前风控参数

```bash
curl -X GET "http://localhost:8080/api/v1/config/risk/okx" \
  -H "Authorization: Bearer YOUR_API_KEY"

# 响应
{
  "exchange": "okx",
  "version": 42,
  "timestamp": "2026-02-22T10:30:00Z",
  "params": {
    "r1_limit": "-0.05",
    "r2_limit": "0.02",
    "r3_limit": "0.30",
    "r4_limit": "-0.03",
    "r5_limit": "0.80",
    "r6_limit": "0.50",
    "r7_max_leverage": "10",
    "r8_distance": "0.20",
    "min_value": "100",
    "default_leverage": "10"
  },
  "status": "active"
}
```

### 9.2 修改风控参数

```bash
curl -X PUT "http://localhost:8080/api/v1/config/risk/okx" \
  -H "Authorization: Bearer YOUR_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "r1_limit": -0.03,
    "r7_max_leverage": 8
  }'

# 响应（需要确认）
{
  "status": "require_confirmation",
  "challenge_token": "eyJ...",
  "dangerous_changes": {
    "r7_max_leverage": {
      "current": 10,
      "new": 8
    }
  },
  "message": "Please confirm these changes"
}

# 重新请求，加入确认令牌
curl -X PUT "http://localhost:8080/api/v1/config/risk/okx" \
  -H "Authorization: Bearer YOUR_API_KEY" \
  -H "X-Confirm-Token: eyJ..." \
  -d '{...}'

# 成功响应
{
  "status": "success",
  "message": "Risk config updated successfully",
  "version": 43,
  "changes": {
    "r1_limit": -0.03,
    "r7_max_leverage": 8
  },
  "effective_immediately": true
}
```

### 9.3 设置临时覆盖

```bash
# 紧急禁用 R1 规则（日亏损）1 小时
curl -X POST "http://localhost:8080/api/v1/config/override/okx" \
  -H "Authorization: Bearer YOUR_API_KEY" \
  -d '{
    "rule_id": "R1",
    "enabled": false,
    "ttl_seconds": 3600
  }'

# 响应
{
  "status": "success",
  "message": "Override set for R1",
  "expires_in_seconds": 3600
}

# 查看活跃的覆盖
curl -X GET "http://localhost:8080/api/v1/config/override/okx" \
  -H "Authorization: Bearer YOUR_API_KEY"

# 响应
{
  "exchange": "okx",
  "overrides": [
    {
      "rule_id": "R1",
      "enabled": false,
      "set_at": "2026-02-22T10:30:00Z",
      "expires_at": "2026-02-22T11:30:00Z"
    }
  ],
  "count": 1
}
```

### 9.4 查看变更历史

```bash
curl -X GET "http://localhost:8080/api/v1/config/history/okx/risk?limit=20" \
  -H "Authorization: Bearer YOUR_API_KEY"

# 响应
{
  "exchange": "okx",
  "history": [
    {
      "version": 43,
      "timestamp": "2026-02-22T10:30:00Z",
      "user_id": "admin_001",
      "user_name": "Alice (admin)",
      "action": "update",
      "changes": {
        "r1_limit": {"old": "-0.05", "new": "-0.03"},
        "r7_max_leverage": {"old": "10", "new": "8"}
      },
      "status": "success"
    },
    {
      "version": 42,
      "timestamp": "2026-02-22T09:00:00Z",
      "user_id": "risk_mgr_002",
      "user_name": "Bob (risk_manager)",
      "action": "update",
      "changes": {
        "r2_limit": {"old": "0.02", "new": "0.015"}
      },
      "status": "success"
    }
  ]
}
```

---

## 10. 总结

### 核心设计原则

1. **三层配置**：静态（需重启）、运行时（热加载）、临时覆盖（会话级）
2. **原子性**：使用 Redis 事务 + 版本控制，防止并发冲突
3. **无缝更新**：参数变更发生在信号处理外部，不影响正在进行的评估
4. **安全第一**：参数范围检查、双重确认、权限控制、审计日志
5. **易于扩展**：所有规则都支持 `update_*()` 方法，新规则易集成

### 下一步行动

1. **立即启动 Phase 1**（基础架构）
   - 完成 ConfigManager 原型
   - 完成 API 路由原型
   - 运行集成测试

2. **并行准备**
   - 梳理当前规则阈值的合理范围
   - 设计权限模型和用户角色
   - 准备审计日志存储方案

3. **计划上线**
   - MVP 版本：4 周内
   - 完整版本：8 周内

---

**文档编写**：Config Architect
**最后更新**：2026-02-22
**版本**：1.0
