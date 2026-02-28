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

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from ztrade.webapi.auth import verify_api_key
from ztrade.webapi.routes import nodes, positions, orders, risk, backtest, webhook, ws, ai, config, trades, decisions
from ztrade.webapi.routes import alerts, strategy, market, audit
from ztrade.webapi import deps
from ztrade.infra.decision_store import DecisionStore
from ztrade.infra.audit_logger import AuditLogger

logger = logging.getLogger(__name__)

_STATIC_DIR = Path(__file__).parent / "static" / "admin"


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Z-Trade WebAPI starting up")

    # Initialize DecisionStore
    try:
        decision_store = DecisionStore(db_path="data/decisions.db", node_id="unknown")
        deps.configure(decision_store=decision_store)
        decisions.init_decision_store(decision_store)
        alerts.init_decision_store(decision_store)
        logger.info("DecisionStore initialized")
    except Exception as e:
        logger.warning("Failed to initialize DecisionStore: %s", e)

    # Initialize AuditLogger
    try:
        audit_logger = AuditLogger(log_dir="data/audit_logs", node_id="unknown")
        deps.configure(audit_logger=audit_logger)
        audit.init_audit_logger(audit_logger)
        logger.info("AuditLogger initialized")
    except Exception as e:
        logger.warning("Failed to initialize AuditLogger: %s", e)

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
app.include_router(alerts.router,    prefix=_API_PREFIX, dependencies=_auth_deps)
app.include_router(strategy.router,  prefix=_API_PREFIX, dependencies=_auth_deps)
app.include_router(market.router,    prefix=_API_PREFIX, dependencies=_auth_deps)
app.include_router(audit.router,     prefix=_API_PREFIX, dependencies=_auth_deps)
app.include_router(ws.router)         # WebSocket at /ws


# ---------------------------------------------------------------------------
# Exception handlers — uniform {code, message, data} envelope
# ---------------------------------------------------------------------------

@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"code": exc.status_code, "message": exc.detail, "data": None},
    )


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error("Unhandled exception: %s", exc, exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"code": 500, "message": str(exc), "data": None},
    )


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
