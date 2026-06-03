"""Server-side config reader for watchlist, weights, and risk YAML files.

Reads the live engine config so the dashboard can display current thresholds.
"""

from pathlib import Path
import os
import yaml

ENGINE_ROOT = Path(__file__).resolve().parent.parent.parent  # mt-engine/


def _load_yaml(relative_path: str) -> dict:
    path = ENGINE_ROOT / relative_path
    if not path.exists():
        return {}
    with open(path) as f:
        return yaml.safe_load(f) or {}


def _env_bool(name: str, default: bool = False) -> bool:
    v = os.environ.get(name, "").lower()
    return v in ("1", "true", "yes", "on")


def read_watchlist() -> dict:
    """Return the full watchlist dict keyed by ticker."""
    data = _load_yaml("config/watchlist.yaml")
    return data.get("tokens", {})


def read_weights() -> dict:
    """Return scoring weights as a dict."""
    data = _load_yaml("config/weights.yaml")
    return {
        "sentiment": data.get("w1_sentiment", 0.30),
        "velocity": data.get("w2_velocity", 0.20),
        "price_momentum": data.get("w3_price_momentum", 0.35),
        "confluence": data.get("w4_confluence", 0.10),
        "manipulation": data.get("w5_manipulation", 0.05),
    }


def read_risk() -> dict:
    """Return risk gate parameters."""
    data = _load_yaml("config/risk.yaml")
    return {
        "min_liquidity_usd": data.get("min_liquidity_usd", 100000),
        "cooldown_minutes": data.get("cooldown_minutes", 15),
        "max_daily_decisions_per_ticker": data.get("max_daily_decisions_per_ticker", 15),
        "max_price_gap_pct": data.get("max_price_gap_pct", 12.0),
        "max_market_staleness_seconds": data.get("max_market_staleness_seconds", 300),
    }


def read_thresholds() -> dict:
    """Return decision thresholds from environment (with defaults)."""
    return {
        "buy_threshold": float(os.environ.get("DECISION_BUY_THRESHOLD", "0.25")),
        "strong_buy_threshold": float(os.environ.get("DECISION_STRONG_BUY_THRESHOLD", "0.50")),
        "sell_threshold": float(os.environ.get("DECISION_SELL_THRESHOLD", "-0.25")),
        "strong_sell_threshold": float(os.environ.get("DECISION_STRONG_SELL_THRESHOLD", "-0.50")),
    }


def read_engine_config() -> dict:
    """Aggregate all engine config for the /api/config endpoint."""
    return {
        "weights": read_weights(),
        "risk": read_risk(),
        "thresholds": read_thresholds(),
        "scorer_cadence_seconds": 10,
        "finbert_enabled": _env_bool("FINBERT_ENABLED", True),
        "llm_escalation_enabled": _env_bool("LLM_ESCALATION_ENABLED", False),
        "manipulation_enabled": _env_bool("MANIPULATION_ENABLED", True),
    }
