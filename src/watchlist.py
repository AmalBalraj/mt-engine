from pathlib import Path

import yaml


def load_tickers(path: str | Path) -> list[str]:
    with open(path) as f:
        data = yaml.safe_load(f)
    tokens = data.get("tokens") or {}
    return sorted(tokens.keys())
