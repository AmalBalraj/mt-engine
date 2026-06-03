from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
from pathlib import Path

from config.settings import EngineSettings
from src.backtest.engine import BacktestReplayEngine, BacktestRunConfig
from src.backtest.sweep import run_sweep
from src.logging_config import configure_logging
from src.redis_client import build_redis_client
from src.scoring.decision_mapper import DecisionThresholds
from src.scoring.risk_config import RiskConfig
from src.scoring.weights import ScoringWeights
from src.watchlist import load_tickers


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python3 -m src.backtest")
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--ticker", default="")
    parser.add_argument("--weights", default="config/weights.yaml")
    parser.add_argument("--sweep", action="store_true")
    parser.add_argument("--sweep-grid", default=None)
    parser.add_argument("--results-dir", default="backtest_results")
    return parser.parse_args(argv)


async def async_main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    settings = EngineSettings()
    configure_logging(settings.log_level)

    tickers = load_tickers(settings.watchlist_file)
    ticker_filter = {t.strip().upper() for t in args.ticker.split(",") if t.strip()} or None
    redis_client = build_redis_client(settings.redis)
    await redis_client.ping()
    config = BacktestRunConfig(
        start_ts=_parse_ts(args.start),
        end_ts=_parse_ts(args.end),
        tickers=tickers,
        ticker_filter=ticker_filter,
        weights=ScoringWeights.from_yaml(args.weights),
        risk_config=RiskConfig.from_yaml(settings.risk_file),
        thresholds=DecisionThresholds.from_env(),
        results_dir=Path(args.results_dir),
    )
    try:
        if args.sweep:
            await run_sweep(redis_client, config, args.sweep_grid)
        else:
            result = await BacktestReplayEngine(redis_client, config).run()
            print(f"JSON report: {result.report_path}")
    finally:
        await redis_client.aclose()


def _parse_ts(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def main() -> None:
    asyncio.run(async_main())


if __name__ == "__main__":
    main()
