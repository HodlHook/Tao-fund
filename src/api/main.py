"""
TAO Fund API — FastAPI application.

Serves scored subnet data to the React frontend.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.api.routers import backtest, execution, fund, health, subnets, validators
from src.api.routers.scanner_router import router as scanner_router
from src.db.connection import create_all_tables


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_all_tables()
    yield


app = FastAPI(
    title="TAO Fund API",
    description="Bittensor subnet parabolic prediction scores",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],   # tightened in production
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router,      prefix="/api/v1",         tags=["health"])
app.include_router(scanner_router,     prefix="/api/v1/scanner", tags=["scanner"])
app.include_router(subnets.router,     prefix="/api/v1",         tags=["subnets"])
app.include_router(validators.router,  prefix="/api/v1",         tags=["validators"])
app.include_router(backtest.router,    prefix="/api/v1",         tags=["backtest"])
app.include_router(execution.router,   prefix="/api/v1",         tags=["execution"])
app.include_router(fund.router,        prefix="/api/v1",         tags=["fund"])
