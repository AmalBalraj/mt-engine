"""Manipulation-detector configuration (Pydantic), loaded from
config/manipulation.yaml. Mirrors RiskConfig's shape; missing keys fall back
to the documented defaults so a partial or absent file never crashes startup.
"""

from __future__ import annotations

import yaml
from pydantic import BaseModel, Field


class ManipulationConfig(BaseModel):
    model_config = {"extra": "ignore", "frozen": True}

    new_account_credibility_max: float = Field(default=0.3)
    new_account_share_min: float = Field(default=0.5)
    new_account_count_min: int = Field(default=10)

    text_similarity_share_min: float = Field(default=0.3)
    text_similarity_min_count: int = Field(default=5)

    source_monoculture_count_min: int = Field(default=20)

    manipulation_ttl_seconds: int = Field(default=1800)
    interval_seconds: int = Field(default=60)

    @classmethod
    def from_yaml(cls, path: str) -> "ManipulationConfig":
        try:
            with open(path) as f:
                data = yaml.safe_load(f) or {}
        except FileNotFoundError:
            data = {}
        return cls(**data)
