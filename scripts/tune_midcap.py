"""Joint config sweep for the Solana mid-cap profile.

Replays the historical Redis streams (market:raw / social:* ) through the
backtest engine for every combination of scoring weights, decision thresholds
and a couple of risk-gate knobs, then ranks configs by a *robust* objective
rather than the raw cumulative-return number alone.

Objective per config:
    - mean signed 1h return per actionable (BUY/SELL) decision  -> edge
    - win rate (good / (good+bad))                              -> direction
    - require >= MIN_TRADES actionable, non-stale decisions      -> not a fluke

Usage:
    python3 scripts/tune_midcap.py --start 2026-05-27T22:00:00Z \
        --end 2026-05-29T17:00:00Z --top 15
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean

# Both mt-engine and mt-scraper are installed editable and both ship a top-level
# `config` package; ensure THIS project root wins over the sibling install.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config.settings import EngineSettings
from src.backtest.engine import BacktestReplayEngine, BacktestRunConfig
from src.models.decision import Action
from src.redis_client import build_redis_client
from src.scoring.decision_mapper import DecisionThresholds
from src.scoring.risk_config import RiskConfig
from src.scoring.weights import ScoringWeights
from src.watchlist import load_tickers

MIN_TRADES = 8  # ignore configs that barely trade; their numbers are noise

# Grids. Kept deliberately small + defensible for mid-caps:
# more sentiment/velocity weight than the meme profile, less raw price-chasing.
W1 = [0.25, 0.35]          # sentiment
W2 = [0.15, 0.25]          # velocity
W3 = [0.30, 0.40, 0.50]    # price momentum
W4 = 0.10                  # confluence (fixed)
W5 = 0.05                  # manipulation (fixed)
BUY_THRESHOLDS = [0.18, 0.25, 0.32]   # strong_buy = 2x buy (symmetric sells)
MIN_LIQUIDITY = [50_000.0, 150_000.0]
COOLDOWN_MINUTES = [10.0]


def _parse_ts(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


ACTIONABLE = {Action.BUY.value, Action.STRONG_BUY.value, Action.SELL.value, Action.STRONG_SELL.value}


def objective(metrics: dict) -> dict:
    """Compute robust per-config stats from the engine's outcome list."""
    rets: list[float] = []
    wins = losses = 0
    for o in metrics["outcomes"]:
        if o["action"] not in ACTIONABLE:
            continue
        r = o["returns"].get("1h")
        if r is None:
            continue
        signed = -r if o["action"] in (Action.SELL.value, Action.STRONG_SELL.value) else r
        rets.append(signed)
        if o["classification"] == "good":
            wins += 1
        elif o["classification"] == "bad":
            losses += 1
    n = len(rets)
    return {
        "trades": n,
        "mean_edge": mean(rets) if rets else 0.0,
        "total_edge": sum(rets),
        "win_rate": (wins / (wins + losses)) if (wins + losses) else None,
        "wins": wins,
        "losses": losses,
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", required=True)
    ap.add_argument("--end", required=True)
    ap.add_argument("--top", type=int, default=15)
    args = ap.parse_args()

    settings = EngineSettings()
    tickers = load_tickers(settings.watchlist_file)
    redis_client = build_redis_client(settings.redis)
    await redis_client.ping()

    combos = list(itertools.product(W1, W2, W3, BUY_THRESHOLDS, MIN_LIQUIDITY, COOLDOWN_MINUTES))
    print(f"Running {len(combos)} configs over {len(tickers)} tickers...\n")

    rows = []
    try:
        for i, (w1, w2, w3, buy, minliq, cd) in enumerate(combos, 1):
            cfg = BacktestRunConfig(
                start_ts=_parse_ts(args.start),
                end_ts=_parse_ts(args.end),
                tickers=tickers,
                weights=ScoringWeights(w1, w2, w3, W4, W5),
                thresholds=DecisionThresholds(
                    strong_buy=round(buy * 2, 3), buy=buy,
                    sell=-buy, strong_sell=round(-buy * 2, 3),
                ),
                risk_config=RiskConfig(
                    min_liquidity_usd=minliq, cooldown_minutes=cd,
                    max_daily_decisions_per_ticker=30, max_price_gap_pct=15.0,
                    max_market_staleness_seconds=300.0,
                ),
                results_dir=Path("backtest_results/tune"),
            )
            res = await BacktestReplayEngine(redis_client, cfg).run()
            stats = objective(res.metrics)
            rows.append({
                "w": (w1, w2, w3), "buy": buy, "minliq": minliq, "cd": cd,
                **stats,
            })
            print(f"[{i}/{len(combos)}] w={w1}/{w2}/{w3} buy={buy} liq={minliq:.0f} "
                  f"trades={stats['trades']} edge/trade={stats['mean_edge']:+.4%} "
                  f"total={stats['total_edge']:+.4%} win={stats['win_rate']}")
    finally:
        await redis_client.aclose()

    eligible = [r for r in rows if r["trades"] >= MIN_TRADES]
    eligible.sort(key=lambda r: (r["mean_edge"], r["win_rate"] or 0), reverse=True)
    print(f"\n==== TOP {args.top} (>= {MIN_TRADES} trades), ranked by edge/trade ====")
    for r in eligible[: args.top]:
        print(f"edge/trade={r['mean_edge']:+.4%} total={r['total_edge']:+.4%} "
              f"win={r['win_rate']} trades={r['trades']} "
              f"| w1={r['w'][0]} w2={r['w'][1]} w3={r['w'][2]} buy={r['buy']} "
              f"liq={r['minliq']:.0f} cd={r['cd']}")


if __name__ == "__main__":
    asyncio.run(main())
