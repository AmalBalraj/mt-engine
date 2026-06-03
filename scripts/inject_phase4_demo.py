"""
Phase 4 verification injector — exercises the risk / sanity gate end-to-end
without mt-scraper running. NOT for production; debugging only.

Seeds three bullish tickers with identical strong-positive sentiment +
velocity baselines so the composite scorer wants to emit BUY for all three.
The only thing that differs is what the risk gate sees:

  - JUP  : healthy liquidity ($500k), clean price history  → BUY survives
  - WIF  : LOW liquidity ($8k, below the $50k floor)        → forced HOLD
           (checks_failed = ["liquidity_below_floor"])
  - BONK : healthy liquidity, but a +25% price jump in <60s → forced HOLD
           (checks_failed = ["price_gap_exceeded"])

After running this, `python3 -m src` should emit exactly one non-HOLD
decision (JUP → BUY) on the first tick, and the blocked-reason counters
`engine:gate:blocked:liquidity_below_floor` and
`engine:gate:blocked:price_gap_exceeded` should appear in Redis.

Env: REDIS_HOST / REDIS_PORT (default localhost:6379).
"""
import json
import os
import sys
import time

import redis
from dotenv import load_dotenv

load_dotenv()

# ticker -> (liquidity_usd, [(age_seconds, price), ...] most-recent last)
TICKERS = {
    "JUP": (500_000.0, [(600, 0.180), (300, 0.185), (60, 0.195), (0, 0.205)]),
    "WIF": (8_000.0, [(600, 2.10), (300, 2.12), (60, 2.15), (0, 2.18)]),
    # BONK: prior snapshot at t-30s then a +25% jump now → price-gap trips.
    "BONK": (500_000.0, [(600, 0.000020), (300, 0.0000205), (30, 0.0000210), (0, 0.0000263)]),
}


def main():
    r = redis.Redis(
        host=os.getenv("REDIS_HOST", "localhost"),
        port=int(os.getenv("REDIS_PORT", "6379")),
        password=os.getenv("REDIS_PASSWORD") or None,
        decode_responses=False,
    )
    r.ping()
    now_ms = int(time.time() * 1000)

    # --- Seed sentiment baseline (1h history, outside 5m) -------------------
    for ticker in TICKERS:
        agg = f"engine:sentiment:{ticker}"
        for i in range(16):
            ts = now_ms - (10 * 60_000 + i * 2_000)
            member = json.dumps(
                {"id": f"hist:{ticker}:{i}", "s": 0.6, "w": 1.0},
                separators=(",", ":"), sort_keys=True,
            )
            r.zadd(agg, {member: ts})
            src = ("twitter", "telegram")[i % 2]
            r.zadd(f"engine:sentiment:{ticker}:{src}", {member: ts})
        print(f"  seeded sentiment baseline for {ticker}")

    # --- Fresh bullish posts via XADD social:raw ----------------------------
    posts = []
    for ticker in TICKERS:
        posts += [
            ("twitter", ticker, f"${ticker} is absolutely mooning, breakout incoming!"),
            ("twitter", ticker, f"Massive volume into ${ticker}, this is just the start"),
            ("twitter", ticker, f"Bullish AF on ${ticker}, perfect chart"),
            ("telegram", ticker, f"{ticker} breakout confirmed, huge green candles"),
            ("telegram", ticker, f"Accumulating {ticker} heavily, all gas no brakes"),
        ]
    for i, (source, ticker, body) in enumerate(posts):
        payload = {
            "id": f"phase4:demo:{ticker}:{i}",
            "source": source,
            "channel": f"phase4:{ticker}",
            "body": body,
            "tickers_mentioned": [ticker],
            "author": {"username": "tester", "credibility_score": 0.8},
            "raw_score": 5,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
        }
        r.xadd("social:raw", {"data": json.dumps(payload)})
    print(f"  injected {len(posts)} fresh social:raw entries")

    # --- Market snapshots + hash liquidity ----------------------------------
    for ticker, (liq, points) in TICKERS.items():
        zkey = f"engine:market:{ticker}"
        for age_s, price in points:
            ts = now_ms - age_s * 1000
            member = json.dumps(
                {
                    "buy_sell_ratio": 1.0,
                    "liquidity_usd": liq,
                    "price_usd": price,
                    "volume_24h": 1_000_000.0,
                },
                separators=(",", ":"), sort_keys=True,
            )
            r.zadd(zkey, {member: ts})
        r.hset(
            f"engine:state:{ticker}",
            mapping={
                "latest_price_usd": str(points[-1][1]),
                "liquidity_usd": str(liq),
                "volume_24h": "1000000.0",
                "buy_sell_ratio": "1.0",
            },
        )
        # Clear prior decision state so nothing is suppressed/cooled-down.
        r.hdel(
            f"engine:state:{ticker}",
            "last_decision", "last_decision_at",
            "last_nonhold_action", "last_nonhold_at_ms",
        )
        print(f"  seeded {len(points)} market snapshots for {ticker} (liq=${liq:,.0f})")

    print("done.")


if __name__ == "__main__":
    sys.exit(main())
