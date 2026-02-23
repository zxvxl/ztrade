from dotenv import load_dotenv
load_dotenv()

import logging
logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')

import uvicorn
from ztrade.core.config import TradingConfig
from ztrade.trading_node.node import TradingNode
from ztrade.webapi import deps
from ztrade.webapi.app import app

def main():
    # 1. 加载环境变量/配置
    cfg = TradingConfig.from_env()
    
    # 2. 初始化 Redis 客户端并注入 WebAPI 依赖
    import redis
    
    redis_client = None
    if cfg.redis_url:
        redis_client = redis.from_url(cfg.redis_url, decode_responses=True)
    
    deps.configure(redis_client=redis_client)
    
    # 3. 启动交易节点 (连接交易所，例如 OKX)
    node_config = cfg.to_node_config()
    
    node = TradingNode(
        exchange=cfg.exchange, 
        mode=cfg.mode,
        redis_client=redis_client, # 传入初始化好的 Redis 客户端
        config=node_config
    )
    node.start()
    
    # 4. 注册策略到 SignalEngine
    _register_strategies(node, cfg)
    
    # 5. 注册到 WebAPI 以供管理后台访问
    deps.register_node(cfg.exchange, node)
    
    # 6. 启动 Web 服务
    uvicorn.run(app, host="0.0.0.0", port=8080)


def _register_strategies(node: TradingNode, cfg: TradingConfig) -> None:
    """Load and register strategies with the SignalEngine.

    Reads the strategy configuration from TradingConfig and registers
    each strategy instance.  If no strategies are configured, falls back
    to MACrossStrategy with default parameters for the configured symbols.
    """
    signal_engine = node._signal_engine
    clock = node._clock

    # Default: register MACrossStrategy for each configured symbol
    symbols = getattr(cfg, 'symbols', [])
    if not symbols:
        symbols = [getattr(cfg, 'symbol', 'BTC-USDT')]

    from ztrade.signal.strategies.ma_cross import MACrossStrategy

    for symbol in symbols:
        strategy = MACrossStrategy(
            clock=clock,
            instrument_id=symbol,
            fast_period=5,
            slow_period=20,
        )
        signal_engine.register_strategy(strategy)
        logging.info("Registered MACrossStrategy for %s", symbol)


if __name__ == "__main__":
    main()
