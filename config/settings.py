from pydantic_settings import BaseSettings
from pydantic import Field


class RedisSettings(BaseSettings):
    host: str = "localhost"
    port: int = 6379
    password: str = ""
    db: int = 0

    model_config = {
        "env_prefix": "REDIS_",
        "env_file": ".env",
        "extra": "ignore",
    }


class EngineSettings(BaseSettings):
    redis: RedisSettings = Field(default_factory=RedisSettings)

    watchlist_file: str = "config/watchlist.yaml"
    weights_file: str = "config/weights.yaml"
    risk_file: str = "config/risk.yaml"
    manipulation_file: str = "config/manipulation.yaml"
    scoring_interval_seconds: int = 10
    health_port: int = 8082
    heartbeat_ttl_seconds: int = 90
    consumer_group: str = "sentiment-engine"
    consumer_name: str = "engine-1"

    # Tier 2 — FinBERT. On by default; the first run downloads ~400MB to
    # ~/.cache/huggingface/. Set FINBERT_ENABLED=false to run VADER-only.
    finbert_enabled: bool = True
    finbert_batch_size: int = 8
    finbert_batch_wait_seconds: float = 1.0

    # Tier 3 — LLM escalation. Off by default.
    llm_escalation_enabled: bool = False
    llm_escalation_engagement_threshold: int = 100
    llm_daily_cap: int = 200
    # Provider: "anthropic" (Claude) or "deepseek"/"openai" (OpenAI-compatible).
    llm_provider: str = "anthropic"
    llm_model: str = "claude-haiku-4-5-20251001"
    # OpenAI-compatible endpoint (used when provider is deepseek/openai).
    llm_base_url: str = "https://api.deepseek.com"
    anthropic_api_key: str = ""
    deepseek_api_key: str = ""

    # Decision thresholds (configurable for different market regimes).
    # Meme-coins / volatile DEX: lower thresholds catch more moves.
    # Defaults match ARCHITECTURE.md Phase 3 thresholds.
    decision_buy_threshold: float = 0.40
    decision_strong_buy_threshold: float = 0.70
    decision_sell_threshold: float = -0.40
    decision_strong_sell_threshold: float = -0.70

    # Manipulation detector.
    manipulation_enabled: bool = True

    # Multi-signal quality gate — env override for risk.yaml defaults.
    # Set SIGNAL_QUALITY_MIN_SIGNALS=1 to disable (allow single-signal trades).
    signal_quality_min_signals: int = 2
    signal_quality_active_threshold: float = 0.2

    log_level: str = "INFO"
    environment: str = "dev"

    model_config = {
        "env_file": ".env",
        "extra": "ignore",
    }

    def __init__(self, **values):
        if "redis" not in values:
            values["redis"] = RedisSettings()
        super().__init__(**values)
