"""Pydantic models matching the engine's data contracts."""

from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel, Field


# ── Decision ──────────────────────────────────────────────────────────────

class ScoreComponents(BaseModel):
    sentiment_signal: float = 0.0
    velocity_signal: float = 0.0
    price_momentum_signal: float = 0.0
    confluence_bonus: float = 0.0
    manipulation_penalty: float = 0.0
    raw_score_before_clip: float = 0.0


class DecisionContext(BaseModel):
    social_post_count_15m: int = 0
    avg_sentiment_15m: float = 0.0
    sentiment_avg_5m: float = 0.0
    sentiment_avg_1h: float = 0.0
    sentiment_momentum_5m: float = 0.0
    mention_count_5m: int = 0
    mention_count_1h: int = 0
    latest_price_usd: Optional[float] = None
    price_change_5m: Optional[float] = None
    liquidity_usd: Optional[float] = None
    volume_24h: Optional[float] = None
    source_breakdown: dict = Field(default_factory=dict)


class RiskGateResult(BaseModel):
    passed: bool = True
    checks_run: list[str] = Field(default_factory=list)
    checks_failed: list[str] = Field(default_factory=list)


class Decision(BaseModel):
    id: str
    ticker: str
    timestamp: datetime
    action: str  # STRONG_BUY | BUY | HOLD | SELL | STRONG_SELL
    confidence: float
    composite_score: float
    components: ScoreComponents = Field(default_factory=ScoreComponents)
    context: DecisionContext = Field(default_factory=DecisionContext)
    reasons: list[str] = Field(default_factory=list)
    risk_gate: RiskGateResult = Field(default_factory=RiskGateResult)


# ── Ticker state (from engine:state:{TICKER} hash) ────────────────────────

class TickerState(BaseModel):
    ticker: str
    composite_score: Optional[float] = None
    last_decision: Optional[str] = None
    last_decision_at: Optional[datetime] = None
    latest_price_usd: Optional[float] = None
    price_change_5m: Optional[float] = None
    price_change_1h: Optional[float] = None
    price_change_24h: Optional[float] = None
    liquidity_usd: Optional[float] = None
    volume_24h: Optional[float] = None
    buy_sell_ratio: Optional[float] = None
    market_updated_at: Optional[datetime] = None
    sentiment_avg_5m: Optional[float] = None
    sentiment_avg_15m: Optional[float] = None
    sentiment_avg_1h: Optional[float] = None
    sentiment_momentum_5m: Optional[float] = None
    mention_count_5m: Optional[int] = None
    mention_count_15m: Optional[int] = None
    mention_count_1h: Optional[int] = None
    velocity_zscore: Optional[float] = None
    source_breakdown_5m: Optional[dict] = None
    source_sentiment_5m: Optional[dict] = None

    # Watchlist enrichment (merged server-side)
    name: Optional[str] = None
    market_cap_usd: Optional[int] = None
    mint_address: Optional[str] = None


# ── Health ────────────────────────────────────────────────────────────────

class ComponentHealth(BaseModel):
    status: str
    last_heartbeat_age_seconds: Optional[float] = None
    details: dict = Field(default_factory=dict)


class HealthResponse(BaseModel):
    status: str  # "healthy" | "degraded" | "unhealthy"
    components: dict[str, ComponentHealth]
    uptime_seconds: Optional[float] = None


# ── Social feed ───────────────────────────────────────────────────────────

class ScoredPost(BaseModel):
    post_id: str
    tickers: list[str] = Field(default_factory=list)
    sentiment: float = 0.0
    confidence: float = 0.0
    model_used: str = "vader"
    source: str = "unknown"  # twitter | reddit | telegram
    text_snippet: Optional[str] = None
    timestamp: Optional[datetime] = None


# ── Trending / velocity ───────────────────────────────────────────────────

class TrendingTicker(BaseModel):
    ticker: str
    mention_count: int = 0
    mentions_per_minute: float = 0.0
    zscore: float = 0.0
    window_counts: dict = Field(default_factory=dict)
    sources: dict = Field(default_factory=dict)


# ── Market snapshot ───────────────────────────────────────────────────────

class MarketSnapshot(BaseModel):
    timestamp: datetime
    price_usd: Optional[float] = None
    volume_24h: Optional[float] = None
    liquidity_usd: Optional[float] = None
    market_cap: Optional[float] = None
