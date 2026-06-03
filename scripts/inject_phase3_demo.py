"""
Inject synthetic social + market entries into the live mt-scraper Redis so
Phase 3 can be verified end-to-end without mt-scraper itself running.

What it does (NOT for production — debugging only):

  - For three tickers, pushes ~18 historical social entries into
    `engine:sentiment:{ticker}` directly so the 1h baseline (>= 12 posts)
    is established BEFORE the engine sees its first 5m bucket.
  - Then injects ~12 fresh social posts via XADD social:raw, spread across
    twitter + telegram, with strong positive (JUP) or negative (BTC)
    sentiment.
  - Pushes price snapshots for the same tickers into
    `engine:market:{ticker}` with a 5m+ window of history so price_change_5m
    resolves to a non-trivial value.

After running this, `python3 -m src` should produce non-HOLD decisions for
JUP (BUY/STRONG_BUY) and BTC (SELL/STRONG_SELL) on the next scoring tick.
"""
import json
import os
import sys
import time

import redis
from dotenv import load_dotenv

load_dotenv()

PRICE_HISTORY = {
    # ticker: [(age_seconds, price), ...] — most-recent last.
    "JUP": [(600, 0.180), (300, 0.185), (60, 0.195), (0, 0.205)],
    "BTC": [(600, 67000.0), (300, 66500.0), (60, 65500.0), (0, 65000.0)],
    "SOL": [(600, 150.0), (300, 150.5), (60, 151.0), (0, 152.0)],
}


def main():
    r = redis.Redis(
        host=os.getenv("REDIS_HOST", "localhost"),
        port=6379,
        password=os.getenv("REDIS_PASSWORD") or None,
        decode_responses=False,
    )
    r.ping()

    now_ms = int(time.time() * 1000)

    # --- Seed sentiment baseline so velocity z-score has a baseline ----------
    # Drop 16 stale entries per ticker INSIDE the last 1h but OUTSIDE the last
    # 5m so the baseline = 1h/12 is well above 1.
    for ticker, sentiment, sources in [
        ("JUP", +0.6, ["twitter", "telegram"]),
        ("BTC", -0.6, ["twitter", "reddit"]),
        ("SOL", +0.2, ["twitter"]),
    ]:
        agg = f"engine:sentiment:{ticker}"
        for i in range(16):
            # spread between t-10m and t-55m so they're inside 1h, outside 5m
            ts = now_ms - (10 * 60_000 + i * 2_000)
            member = json.dumps(
                {"id": f"hist:{ticker}:{i}", "s": sentiment, "w": 1.0},
                separators=(",", ":"),
                sort_keys=True,
            )
            r.zadd(agg, {member: ts})
            # Also into per-source so confluence eventually fires.
            src = sources[i % len(sources)]
            r.zadd(f"engine:sentiment:{ticker}:{src}", {member: ts})
        print(f"  seeded 16 stale sentiment entries for {ticker}")

    # --- Live posts via XADD social:raw -------------------------------------
    posts = [
        # JUP: cluster of strongly positive across twitter + telegram
        ("twitter", "JUP", "$JUP is absolutely mooning, breakout incoming!"),
        ("twitter", "JUP", "Massive volume into $JUP, this is just the start"),
        ("twitter", "JUP", "Bullish AF on $JUP, perfect chart"),
        ("twitter", "JUP", "$JUP looking insane, can't believe the strength"),
        ("twitter", "JUP", "Best long setup of the week is $JUP, all gas"),
        ("telegram", "JUP", "JUP breakout confirmed, huge volume green candles"),
        ("telegram", "JUP", "JUP is the move this week, accumulating heavily"),
        ("telegram", "JUP", "Bullish on JUP, perfect entry level, all-in"),
        # BTC: cluster of strongly negative across twitter + reddit
        ("twitter", "BTC", "BTC is dumping hard, terrible price action, run"),
        ("twitter", "BTC", "BTC absolutely getting crushed, awful"),
        ("twitter", "BTC", "Worst BTC chart I've seen, very bearish"),
        ("reddit", "BTC", "BTC looks dead, completely bearish breakdown"),
        ("reddit", "BTC", "BTC support gone, panic selling everywhere"),
    ]
    for i, (source, ticker, body) in enumerate(posts):
        payload = {
            "id": f"phase3:demo:{ticker}:{i}",
            "source": source,
            "channel": f"phase3:{ticker}",
            "body": body,
            "tickers_mentioned": [ticker],
            "author": {"username": "tester", "credibility_score": 0.8},
            "raw_score": 5,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
        }
        r.xadd("social:raw", {"data": json.dumps(payload)})
    print(f"  injected {len(posts)} fresh social:raw entries")

    # --- Market snapshots with history --------------------------------------
    for ticker, points in PRICE_HISTORY.items():
        zkey = f"engine:market:{ticker}"
        for age_s, price in points:
            ts = now_ms - age_s * 1000
            member = json.dumps(
                {
                    "buy_sell_ratio": 1.0,
                    "liquidity_usd": 500_000.0,
                    "price_usd": price,
                    "volume_24h": 1_000_000.0,
                },
                separators=(",", ":"),
                sort_keys=True,
            )
            r.zadd(zkey, {member: ts})
        # Also update the latest_price_usd on the hash so the context surfaces it.
        r.hset(
            f"engine:state:{ticker}",
            mapping={
                "latest_price_usd": str(points[-1][1]),
                "liquidity_usd": "500000.0",
                "volume_24h": "1000000.0",
                "buy_sell_ratio": "1.0",
            },
        )
        print(f"  seeded {len(points)} market snapshots for {ticker}")

    # Clear last_decision so duplicate-HOLD suppression doesn't hide the move.
    for ticker in ("JUP", "BTC", "SOL"):
        r.hdel(f"engine:state:{ticker}", "last_decision", "last_decision_at")

    print("done.")


if __name__ == "__main__":
    sys.exit(main())
