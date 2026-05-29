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
    llm_model: str = "claude-haiku-4-5-20251001"
    anthropic_api_key: str = ""

    # Manipulation detector.
    manipulation_enabled: bool = True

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
