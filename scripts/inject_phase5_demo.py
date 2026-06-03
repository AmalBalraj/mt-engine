"""Phase 5 live-demo injector.

Seeds the live `social:raw` / `market:raw` streams with two scenarios:

  1. JUP — a handful of *varied* genuinely-bullish posts from credible authors
     across two sources. Exercises the FinBERT tier cleanly: each lands on
     `social:scored` with both `sentiment` (FinBERT) and `vader_sentiment`.

  2. BONK — a scripted coordinated pump: 25 *identical*, low-credibility posts
     all from telegram. Trips all three manipulation heuristics
     (new-account burst, text-similarity cluster, source monoculture). A
     healthy-liquidity market snapshot is added so the only thing the risk
     gate can hold on is the manipulation flag — proving the flag forces HOLD.

Run the engine first (so the consumer group delivers these as new messages),
then run this, then watch the logs.

    python3 scripts/inject_phase5_demo.py
"""

import asyncio
import json
import os
from datetime import datetime, timezone

import redis.asyncio as redis
from dotenv import load_dotenv

load_dotenv()

NOW = datetime.now(timezone.utc).isoformat()


def social(post_id, source, body, ticker, cred, raw_score=10):
    return {
        "id": post_id,
        "source": source,
        "channel": f"search:${ticker}",
        "body": body,
        "tickers_mentioned": [ticker],
        "author": {"username": post_id.split(":")[1], "credibility": cred},
        "raw_score": raw_score,
        "reply_count": 0,
        "share_count": 0,
        "created_at": NOW,
    }


def market(ticker, mint, price, liq, vol):
    return {
        "id": f"dexscreener:{ticker}:{int(datetime.now(timezone.utc).timestamp())}",
        "source": "dexscreener",
        "channel": mint,
        "tickers_mentioned": [ticker],
        "raw_metadata": {
            "price_usd": price,
            "volume_24h": vol,
            "liquidity_usd": liq,
            "buy_sell_ratio": 1.4,
            "price_change_24h": 0.05,
        },
        "created_at": NOW,
    }


JUP_POSTS = [
    ("twitter:alice:j1", "twitter", "$JUP breaking out on huge volume, this looks incredibly strong 🚀", 0.85),
    ("twitter:bob:j2", "twitter", "Really impressed with $JUP fundamentals, accumulating more here", 0.78),
    ("telegram:carol:j3", "telegram", "$JUP momentum is fantastic today, bullish continuation likely", 0.8),
    ("telegram:dave:j4", "telegram", "Loving the $JUP setup, strong hands winning big", 0.75),
    ("reddit:erin:j5", "reddit", "$JUP keeps outperforming, genuinely optimistic about this one", 0.7),
]

# Identical copy-paste shill — same body, low credibility, single source.
BONK_SHILL_BODY = "BONK to the moon 🚀 buy now, guaranteed 100x, best play of the year!!!"


async def main():
    c = redis.Redis(
        host=os.getenv("REDIS_HOST", "localhost"),
        port=int(os.getenv("REDIS_PORT", "6379")),
        password=os.getenv("REDIS_PASSWORD") or None,
    )

    for post_id, source, body, cred in JUP_POSTS:
        await c.xadd("social:raw", {"data": json.dumps(social(post_id, source, body, "JUP", cred))})

    for i in range(25):
        post_id = f"telegram:pumpacct{i}:b{i}"
        await c.xadd(
            "social:raw",
            {"data": json.dumps(social(post_id, "telegram", BONK_SHILL_BODY, "BONK", 0.1, raw_score=2))},
        )

    # Healthy-liquidity snapshots so the gate's only block is manipulation.
    await c.xadd("market:raw", {"data": json.dumps(market("BONK", "BONKmint", 0.000028, 1_000_000, 5_000_000))})
    await c.xadd("market:raw", {"data": json.dumps(market("JUP", "JUPmint", 0.92, 2_400_000, 8_500_000))})

    print("Injected: 5 JUP bullish posts, 25 BONK shill posts, 2 market snapshots")
    await c.aclose()


if __name__ == "__main__":
    asyncio.run(main())
