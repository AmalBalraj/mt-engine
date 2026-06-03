"""Dashboard backend — read-only API over Redis for mt-engine monitoring.

Run:  uvicorn dashboard.backend.main:app --host 0.0.0.0 --port 8090
"""

from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .redis_client import init_redis, close_redis
from .routes import decisions, tickers, health, feed, trending, config, ws


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_redis()
    yield
    await close_redis()


app = FastAPI(
    title="mt-engine Dashboard API",
    version="1.0.0",
    description="Read-only monitoring API for the mt-engine crypto sentiment decision engine.",
    lifespan=lifespan,
)

# CORS — allow the frontend from any origin during dev
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Register route modules
app.include_router(decisions.router)
app.include_router(tickers.router)
app.include_router(health.router)
app.include_router(feed.router)
app.include_router(trending.router)
app.include_router(config.router)
app.include_router(ws.router)


@app.get("/")
async def root():
    return {
        "service": "mt-engine Dashboard API",
        "version": "1.0.0",
        "docs": "/docs",
    }
