import json
from datetime import datetime, timedelta, timezone

import pytest

from src.backtest.__main__ import parse_args
from src.backtest.engine import BacktestReplayEngine, BacktestRunConfig
from src.backtest.safety import assert_not_decisions_raw
from src.backtest.sweep import weight_combinations
from src.models.inbound import InboundMarketSnapshot
from src.scoring.weights import ScoringWeights
from src.state.store import TickerStateStore


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


def _market_payload(ticker: str, created_at: datetime, price: float, liq: float = 500000.0) -> str:
    return json.dumps(
        {
            "id": f"m:{ticker}:{created_at.timestamp()}",
            "channel": ticker,
            "tickers_mentioned": [ticker],
            "created_at": created_at.isoformat(),
            "raw_metadata": {
                "price_usd": price,
                "volume_24h": 1000000,
                "liquidity_usd": liq,
                "buy_sell_ratio": 1.1,
                "price_change_24h": 0,
            },
        }
    )


@pytest.mark.asyncio
async def test_replay_engine_uses_backtest_namespace_only(redis_client, tmp_path):
    base = _ts("2026-05-01T00:00:00Z")
    await redis_client.hset("engine:state:JUP", mapping={"preexisting": "1"})
    await redis_client.xadd("market:raw", {"data": _market_payload("JUP", base, 100)}, id=f"{int(base.timestamp()*1000)}-0")
    await redis_client.xadd(
        "social:scored",
        {"data": json.dumps({"post_id": "p", "tickers": ["JUP"], "sentiment": 0.8, "credibility": 1, "source": "twitter", "created_at": (base + timedelta(seconds=1)).isoformat()})},
        id=f"{int((base + timedelta(seconds=1)).timestamp()*1000)}-0",
    )

    result = await BacktestReplayEngine(
        redis_client,
        BacktestRunConfig(
            start_ts=base,
            end_ts=base + timedelta(minutes=1),
            tickers=["JUP"],
            weights=ScoringWeights(w1_sentiment=1.0, w2_velocity=0, w3_price_momentum=0, w4_confluence=0, w5_manipulation=0),
            results_dir=tmp_path,
        ),
    ).run()

    assert (await redis_client.hgetall("engine:state:JUP")) == {b"preexisting": b"1"}
    assert await redis_client.keys("engine:backtest:*")
    assert await redis_client.xlen("decisions:raw") == 0
    assert result.report_path.exists()


@pytest.mark.asyncio
async def test_replay_engine_matches_manual_live_scoring_for_same_state(redis_client):
    base = _ts("2026-05-01T00:00:00Z")
    weights = ScoringWeights(w1_sentiment=1.0, w2_velocity=0, w3_price_momentum=0, w4_confluence=0, w5_manipulation=0)

    store = TickerStateStore(redis_client)
    await store.record_market_snapshot("JUP", InboundMarketSnapshot.from_json(_market_payload("JUP", base, 100)), now_ms=int(base.timestamp() * 1000))
    await store.record_sentiment("JUP", 0.8, 1.0, "p", source="twitter", now_ms=int(base.timestamp() * 1000))
    await store.refresh_sentiment("JUP", now_ms=int(base.timestamp() * 1000))

    engine = BacktestReplayEngine(
        redis_client,
        BacktestRunConfig(start_ts=base, end_ts=base, tickers=["JUP"], weights=weights),
    )
    await engine.reset_backtest_state()
    await engine.store.record_market_snapshot("JUP", InboundMarketSnapshot.from_json(_market_payload("JUP", base, 100)), now_ms=int(base.timestamp() * 1000))
    await engine.store.record_sentiment("JUP", 0.8, 1.0, "p", source="twitter", now_ms=int(base.timestamp() * 1000))
    await engine.score_tickers({"JUP"}, base)

    live_score = engine.scorer.score("JUP", await store.get_snapshot("JUP")).score
    assert engine.decisions[0].composite_score == pytest.approx(live_score)


def test_weight_grid_combinations_are_deterministic():
    combos = weight_combinations({"w1_sentiment": [0.2, 0.3], "w2_velocity": [0.1], "w3_price_momentum": [0.4, 0.5], "w4_confluence": [0.0], "w5_manipulation": [0.0]})
    assert len(combos) == 4
    assert [c.w1_sentiment for c in combos] == [0.2, 0.2, 0.3, 0.3]


def test_cli_flag_parsing_smoke():
    args = parse_args(["--start", "2026-05-01T00:00:00Z", "--end", "2026-05-02T00:00:00Z", "--ticker", "BTC,JUP", "--sweep", "--sweep-grid", "config/sweep.yaml"])
    assert args.start == "2026-05-01T00:00:00Z"
    assert args.ticker == "BTC,JUP"
    assert args.sweep is True


def test_safety_assert_prevents_decisions_raw_publish():
    with pytest.raises(RuntimeError):
        assert_not_decisions_raw("decisions:raw")
