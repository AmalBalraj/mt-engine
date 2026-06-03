"""Config API — current engine configuration."""

from fastapi import APIRouter

from ..config_reader import read_engine_config, read_watchlist

router = APIRouter(prefix="/api/config", tags=["config"])


@router.get("")
async def get_config():
    """Current engine configuration: weights, risk gates, thresholds."""
    return read_engine_config()


@router.get("/watchlist")
async def get_watchlist():
    """Full watchlist with token metadata (names, addresses, market caps)."""
    return {"tokens": read_watchlist()}
