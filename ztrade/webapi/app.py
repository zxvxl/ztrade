"""Z-Trade WebAPI — FastAPI application.

Usage:
    # standalone (no live node)
    uvicorn ztrade.webapi.app:app --host 0.0.0.0 --port 8080 --reload

    # with a TradingNode registered programmatically:
    from ztrade.webapi import deps
    from ztrade.trading_node.node import TradingNode
    node = TradingNode(exchange="binance", mode="paper")
    node.start()
    deps.register_node("binance", node)
    uvicorn.run(app, host="0.0.0.0", port=8080)

API prefix: /api/v1/
Admin UI:   /admin/
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from ztrade.webapi.auth import verify_api_key
from ztrade.webapi.routes import nodes, positions, orders, risk, backtest, webhook, ws, ai, config, trades, decisions

logger = logging.getLogger(__name__)

_STATIC_DIR = Path(__file__).parent / "static" / "admin"


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Z-Trade WebAPI starting up")
    yield
    logger.info("Z-Trade WebAPI shutting down")


app = FastAPI(
    title="Z-Trade API",
    version="1.0.0",
    description="Z-Trade automated trading system management API",
    lifespan=lifespan,
)

# CORS — allow local dev and same-origin admin
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# API routes
_API_PREFIX = "/api/v1"
_auth_deps = [Depends(verify_api_key)]
app.include_router(nodes.router,     prefix=_API_PREFIX, dependencies=_auth_deps)
app.include_router(positions.router, prefix=_API_PREFIX, dependencies=_auth_deps)
app.include_router(orders.router,    prefix=_API_PREFIX, dependencies=_auth_deps)
app.include_router(risk.router,      prefix=_API_PREFIX, dependencies=_auth_deps)
app.include_router(backtest.router,  prefix=_API_PREFIX, dependencies=_auth_deps)
app.include_router(webhook.router,   prefix=_API_PREFIX)
app.include_router(ai.router,        prefix=_API_PREFIX, dependencies=_auth_deps)
app.include_router(config.router,    prefix=_API_PREFIX, dependencies=_auth_deps)
app.include_router(trades.router,     prefix=_API_PREFIX, dependencies=_auth_deps)
app.include_router(decisions.router,  prefix=_API_PREFIX, dependencies=_auth_deps)
app.include_router(ws.router)         # WebSocket at /ws


# Serve admin frontend
if _STATIC_DIR.exists():
    app.mount("/admin/assets", StaticFiles(directory=str(_STATIC_DIR)), name="admin-assets")

    @app.get("/admin", include_in_schema=False)
    @app.get("/admin/", include_in_schema=False)
    async def admin_index():
        return FileResponse(str(_STATIC_DIR / "index.html"))


@app.get("/metrics", tags=["system"])
def metrics():
    from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
    from ztrade.infra.metrics import REGISTRY
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


@app.get("/health", tags=["system"])
def health():
    return {"status": "ok"}


@app.get("/", include_in_schema=False)
def root():
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url="/admin")
