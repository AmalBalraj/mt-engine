from __future__ import annotations

import itertools
import json
from dataclasses import asdict

import yaml

from src.backtest.engine import BacktestReplayEngine, BacktestRunConfig
from src.scoring.weights import ScoringWeights


DEFAULT_GRID = {
    "w1_sentiment": [0.2, 0.3, 0.4],
    "w2_velocity": [0.15, 0.25, 0.35],
    "w3_price_momentum": [0.2, 0.3, 0.4],
    "w4_confluence": [0.05],
    "w5_manipulation": [0.05],
}


async def run_sweep(redis_client, base_config: BacktestRunConfig, grid_path: str | None = None) -> list[dict]:
    grid = load_grid(grid_path)
    leaderboard: list[dict] = []
    for weights in weight_combinations(grid):
        config = BacktestRunConfig(
            start_ts=base_config.start_ts,
            end_ts=base_config.end_ts,
            tickers=base_config.tickers,
            ticker_filter=base_config.ticker_filter,
            weights=weights,
            risk_config=base_config.risk_config,
            thresholds=base_config.thresholds,
            results_dir=base_config.results_dir,
        )
        result = await BacktestReplayEngine(redis_client, config).run()
        leaderboard.append(
            {
                "run_id": result.run_id,
                "weights": asdict(weights),
                "hypothetical_cumulative_return": result.metrics["hypothetical_cumulative_return"],
                "hit_rate": result.metrics["hit_rate"],
                "decisions_by_action": result.metrics["decisions_by_action"],
            }
        )
    leaderboard.sort(
        key=lambda row: (
            row["hypothetical_cumulative_return"],
            row["hit_rate"] if row["hit_rate"] is not None else -1.0,
        ),
        reverse=True,
    )
    out = base_config.results_dir / f"sweep_{base_config.start_ts:%Y%m%d%H%M%S}_{base_config.end_ts:%Y%m%d%H%M%S}.json"
    base_config.results_dir.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"leaderboard": leaderboard}, indent=2, sort_keys=True), encoding="utf-8")
    print(f"Sweep leaderboard written to {out}")
    for i, row in enumerate(leaderboard[:10], start=1):
        print(
            f"{i}. return={row['hypothetical_cumulative_return']:.4%} "
            f"hit_rate={row['hit_rate']} weights={row['weights']}"
        )
    return leaderboard


def load_grid(path: str | None) -> dict[str, list[float]]:
    if path is None:
        return DEFAULT_GRID
    with open(path, "r", encoding="utf-8") as fp:
        data = yaml.safe_load(fp) or {}
    return {key: [float(v) for v in values] for key, values in data.items()}


def weight_combinations(grid: dict[str, list[float]]) -> list[ScoringWeights]:
    keys = list(DEFAULT_GRID)
    merged = {key: grid.get(key, DEFAULT_GRID[key]) for key in keys}
    return [
        ScoringWeights(**dict(zip(keys, combo)))
        for combo in itertools.product(*(merged[key] for key in keys))
    ]


__all__ = ["run_sweep", "load_grid", "weight_combinations", "DEFAULT_GRID"]
