# Decision Engine — Architecture

The next product after `mt-scraper`. Lives in its own repo, runs on the same Oracle Linux server, consumes `mt-scraper`'s Redis streams, and emits continuous **buy / sell / hold** decisions per tracked ticker.

This is the **starting point** — I expect the design to drift as I build. Things called out as "open" near the bottom are the choices I haven't locked in yet.

Suggested repo name: `mt-engine` (alternatives: `mt-decision`, `mt-signals`).

---

## What it does, in one paragraph

`mt-scraper` produces two Redis streams: `social:raw` (people talking about crypto, from Reddit / Telegram / Twitter) and `market:raw` (price / volume / liquidity snapshots from DEX Screener every 60s). The decision engine reads both, scores the sentiment of each social post, combines that with the latest market data per ticker, and on a fixed cadence (default every 10s) decides whether the current evidence justifies `STRONG_BUY / BUY / HOLD / SELL / STRONG_SELL` for each watchlist ticker. Those decisions go into a new Redis stream `decisions:raw` and are queryable via a small HTTP API. The engine **does not place trades** — a separate execution component (phase 2, separate repo or module) subscribes to `decisions:raw` and is the only thing allowed to touch an exchange API. That keeps decision logic and execution logic independently testable, and lets me paper-trade indefinitely without ever wiring up a real exchange key.

---

## Big picture

```
┌──────────────────────────────────────────────────────────────────────────────┐
│                    mt-scraper  (existing repo, same server)                   │
│                                                                              │
│   social:raw stream                          market:raw stream                │
│   (reddit / telegram / twitter)              (dexscreener, ~60s polls)        │
└─────────────┬───────────────────────────────────────┬────────────────────────┘
              │                                       │
       consumer group:                          consumer group:
       "sentiment-engine"                       "sentiment-engine"
              │                                       │
┌─────────────▼───────────────────────────────────────▼────────────────────────┐
│                  DECISION ENGINE   (new repo: mt-engine, same server)        │
│                                                                              │
│  ┌──────────────────────────┐         ┌────────────────────────────────────┐ │
│  │  Social Consumer         │         │  Market Consumer                   │ │
│  │  (async XREADGROUP)      │         │  (async XREADGROUP)                │ │
│  └─────────────┬────────────┘         └──────────────────┬─────────────────┘ │
│                ▼                                         ▼                   │
│  ┌──────────────────────────┐         ┌────────────────────────────────────┐ │
│  │  Sentiment Pipeline      │         │  Market Feature Computer           │ │
│  │  ┌────────────────────┐  │         │  - price_change_5m / 1h            │ │
│  │  │ T1: VADER (~1ms)   │  │         │  - volume_momentum                 │ │
│  │  │ T2: FinBERT (~50ms)│  │         │  - liquidity_usd floor             │ │
│  │  │ T3: LLM (~2s)      │  │         │  - buy/sell ratio Δ                │ │
│  │  └────────────────────┘  │         │                                    │ │
│  │  emits: ScoredPost       │         │  emits: MarketFeatures             │ │
│  └─────────────┬────────────┘         └──────────────────┬─────────────────┘ │
│                │                                         │                   │
│                └────────────────┬────────────────────────┘                   │
│                                 ▼                                            │
│              ┌───────────────────────────────────────┐                       │
│              │  Per-Ticker State Store               │ ◄── Redis hashes      │
│              │  (rolling windows 5m / 15m / 1h)      │     engine:state:JUP  │
│              │  - sentiment avg + momentum           │     engine:state:SOL  │
│              │  - mention velocity z-score           │     ...               │
│              │  - latest price + Δ                   │                       │
│              │  - liquidity, 24h volume, buy/sell    │                       │
│              │  - last decision + cooldown timer     │                       │
│              └────────────────┬──────────────────────┘                       │
│                               ▼                                              │
│              ┌───────────────────────────────────────┐                       │
│              │  Composite Scorer  (runs every 10s)   │                       │
│              │  score =  w1 * sentiment_signal       │                       │
│              │         + w2 * velocity_zscore        │                       │
│              │         + w3 * price_momentum         │                       │
│              │         + w4 * cross_source_confluence│                       │
│              │         - w5 * manipulation_penalty   │                       │
│              │  weights live in config/weights.yaml  │                       │
│              └────────────────┬──────────────────────┘                       │
│                               ▼                                              │
│              ┌───────────────────────────────────────┐                       │
│              │  Decision Mapper                      │                       │
│              │  score >  0.7  → STRONG_BUY           │                       │
│              │  score >  0.4  → BUY                  │                       │
│              │  -0.4..0.4     → HOLD                 │                       │
│              │  score < -0.4  → SELL                 │                       │
│              │  score < -0.7  → STRONG_SELL          │                       │
│              └────────────────┬──────────────────────┘                       │
│                               ▼                                              │
│              ┌───────────────────────────────────────┐                       │
│              │  Risk / Sanity Gate                   │                       │
│              │  ✗ liquidity_usd < $50k          → HOLD│                      │
│              │  ✗ same decision within cooldown → drop│                      │
│              │  ✗ manipulation_flag set         → HOLD│                      │
│              │  ✗ price gap > 10% in 1m         → HOLD│                      │
│              │  ✗ daily decision quota exceeded → drop│                      │
│              └────────────────┬──────────────────────┘                       │
│                               ▼                                              │
│              ┌───────────────────────────────────────┐                       │
│              │  Decision Publisher                   │                       │
│              │  → Redis stream  decisions:raw        │                       │
│              │  → HTTP API      GET /decisions/{tk}  │                       │
│              │  → (optional)    Telegram alerts      │                       │
│              └───────────────────────────────────────┘                       │
│                                                                              │
│  Health server (port 8082) — per-component heartbeats, same pattern as       │
│  mt-scraper's /healthz                                                       │
└──────────────────────────────┬───────────────────────────────────────────────┘
                               │
                               ▼
                ┌──────────────────────────────┐
                │  decisions:raw  (Redis)      │ ◄── consumed by:
                │                              │     • paper-trading executor (P2)
                │                              │     • live order executor   (P3)
                │                              │     • dashboard / archiver
                └──────────────────────────────┘
```

Everything to the left of `decisions:raw` is the engine. Everything to the right is **out of scope** for this repo — that's the executor.

---

## Components, one section each

### Stream consumers (input)

Two long-running async tasks. Each does `XREADGROUP GROUP sentiment-engine <consumer-id> COUNT 100 BLOCK 1000` against its stream, parses the JSON payload into a typed object (`InboundSocialPost` / `InboundMarketSnapshot`), hands it to the next stage, and ACKs.

- Consumer group `sentiment-engine` already exists (mt-scraper creates it on both streams). No setup needed on the engine side beyond connecting.
- The engine can run multiple replicas safely — Redis Streams' consumer-group semantics fan out messages so no message is processed twice.
- Connection retry / backoff: same `BaseScraper`-style supervisor pattern mt-scraper uses (auto-restart on error, heartbeat with status).

### Sentiment pipeline (social posts only)

Three tiers, escalating. Each social post passes through Tier 1 first; only some proceed to Tier 2; very few hit Tier 3.

- **Tier 1 — VADER.** Rule-based lexicon scorer. ~1ms. Filters out clearly neutral posts (compound score in [-0.1, 0.1]) — they don't move the needle.
- **Tier 2 — FinBERT (or CryptoBERT).** Transformer model, runs locally. ~50ms per post. Used for posts that (a) mention a watchlist ticker and (b) survived Tier 1.
- **Tier 3 — LLM (Claude API).** ~2s. Reserved for high-engagement-but-ambiguous posts (FinBERT confidence < 0.6 AND engagement > threshold). Cost-controlled by a daily cap.

Output of this stage: `ScoredPost { post_id, tickers, sentiment (-1..1), confidence (0..1), model_used, engagement_weight, credibility_weight, scored_at }`. Optionally written to an intermediate stream `social:scored` (useful for the archiver and for debugging — *not* required for the scoring pipeline, which can read from in-memory state).

### Market feature computer (market snapshots only)

mt-scraper already gives us pre-cleaned price / volume / liquidity / buy-sell-ratio snapshots in `market:raw` once per minute per mint. The engine just needs to compute *changes* over time.

- Keep the last N (e.g. 60) snapshots per ticker in a Redis sorted set or list.
- Compute on every new snapshot: `price_change_5m`, `price_change_1h`, `volume_momentum` (current vol / 24h-avg vol), `liquidity_delta`, `buy_sell_ratio_delta`.
- This is intentionally light — no fancy TA indicators yet. RSI / MACD / Bollinger can be added later if the scoring engine actually wants them.

Output: updates the per-ticker state store with the latest `MarketFeatures` snapshot.

### Per-ticker state store (Redis)

One Redis hash per ticker (`engine:state:{ticker}`), holding everything the scorer needs:

- Rolling sentiment averages (5m, 15m, 1h) + momentum (Δ between windows)
- Mention counts per window
- Mention velocity z-score (rate vs. historical rate — analogous to mt-scraper's `VelocityTracker` but recomputed here from the consumed posts)
- Source breakdown (`reddit: 12, telegram: 8, twitter: 4` etc.)
- Latest market features
- Last decision + timestamp (for cooldown enforcement)
- A `manipulation_flag` (set by the manipulation detector, if/when built)

Why Redis and not in-process memory? So multiple engine replicas can share state, and so a restart doesn't lose the rolling windows.

### Composite scorer

Runs on a fixed timer (every 10s by default) for each ticker in the watchlist. Pulls the latest state hash, computes:

```
score = w1 * sentiment_signal
      + w2 * velocity_signal
      + w3 * price_momentum_signal
      + w4 * confluence_bonus
      - w5 * manipulation_penalty
```

- All individual signals normalized to roughly [-1, 1].
- Weights stored in `config/weights.yaml`. Default `w1=0.30, w2=0.25, w3=0.30, w4=0.10, w5=0.05` — tuned later via backtesting.
- `confluence_bonus` is positive only when ≥2 sources (e.g. Twitter and Telegram) both spike on the same ticker in the same window. This is a sanity check on "is this real or is one channel hallucinating."

### Decision mapper

Pure function `score → action`. Thresholds in config so they're tweakable without redeploy. Confidence is the absolute score (`abs(score)`).

### Risk / sanity gate

Final filter before publishing. Any check that fails downgrades the decision to `HOLD` (or drops it entirely if it's a `HOLD` already and same as last time — no point publishing duplicates).

Initial check list:
- **Liquidity floor:** don't emit BUY/SELL on a token with < $50k DEX liquidity (avoid wash-trade pump targets).
- **Cooldown:** if the same ticker emitted the same direction within the last N minutes, suppress.
- **Manipulation flag:** if upstream flagged this ticker as coordinated-pump-suspect, force HOLD.
- **Price-gap sanity:** if the latest tick is >10% off the previous one in <1m, suspect bad market data → HOLD.
- **Daily quota:** don't emit more than N decisions per ticker per day (prevents runaway loops).

### Decision publisher (output)

- **Primary:** `XADD decisions:raw * ...` — capped at 100k entries, same convention as mt-scraper's streams.
- **Secondary:** in-memory cache + FastAPI endpoint `GET /decisions/{ticker}` returning the latest decision and its context. Useful for debugging and for a future dashboard.
- **Optional alerting:** STRONG_BUY / STRONG_SELL pings a Telegram bot. Off by default.

### Health server

Same pattern as mt-scraper. JSON endpoint on port 8082 showing last heartbeat per component (social-consumer, market-consumer, scorer, publisher). Docker healthcheck targets it.

---

## Data contracts

### Input — consumed from `social:raw`

Already defined by mt-scraper (`src/models/social_post.py`). The fields the engine cares about:

```jsonc
{
  "id": "twitter:JupiterExchange:1234567890",
  "source": "twitter",                 // reddit | telegram | twitter
  "channel": "search:$JUP",
  "body": "$JUP looking strong, big volume today 🚀",
  "author": {"username": "JupiterExchange", "credibility": 0.9},
  "tickers_mentioned": ["JUP"],
  "raw_score": 150,                    // likes / upvotes
  "reply_count": 12,
  "share_count": 30,
  "created_at": "2026-05-28T14:22:00Z",
  "collected_at": "2026-05-28T14:23:00Z",
  "raw_metadata": { /* source-specific */ }
}
```

### Input — consumed from `market:raw`

Same `SocialPost` shape, but `source = "dexscreener"`, social engagement counters are zero, and the interesting data lives in `raw_metadata`:

```jsonc
{
  "source": "dexscreener",
  "channel": "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN",  // mint address
  "tickers_mentioned": ["JUP"],
  "raw_metadata": {
    "price_usd": 0.89,
    "volume_24h": 8500000,
    "liquidity_usd": 2400000,
    "buys_24h": 1230,
    "sells_24h": 980,
    "buy_sell_ratio": 1.26,
    "price_change_24h": 0.041
  },
  "created_at": "..."
}
```

### Output — published to `decisions:raw`

```jsonc
{
  "id": "decision:JUP:1748443380000",
  "ticker": "JUP",
  "timestamp": "2026-05-28T14:23:00Z",
  "action": "BUY",                          // STRONG_BUY|BUY|HOLD|SELL|STRONG_SELL
  "confidence": 0.62,                       // abs(score)
  "composite_score": 0.62,
  "components": {
    "sentiment_signal": 0.45,
    "velocity_signal": 0.55,
    "price_momentum_signal": 0.30,
    "confluence_bonus": 0.10,
    "manipulation_penalty": 0.0
  },
  "context": {
    "social_post_count_15m": 24,
    "avg_sentiment_15m": 0.42,
    "latest_price_usd": 0.89,
    "price_change_5m": 0.018,
    "liquidity_usd": 2400000,
    "volume_24h": 8500000,
    "source_breakdown": {"twitter": 14, "telegram": 8, "reddit": 2}
  },
  "reasons": ["velocity_spike", "positive_sentiment_momentum", "price_breaking_5m_high"],
  "risk_gate": {"passed": true, "checks_run": ["liquidity_ok", "cooldown_ok", "no_manipulation"]}
}
```

The `reasons` array is a human-readable summary — useful for a dashboard and for justifying the decision later when reviewing performance.

---

## Deployment

- **Same server** as mt-scraper. **Same Redis instance** (the engine connects to `mt-scraper-redis-1`).
- **Separate repo** (`mt-engine`), **separate Docker compose project**, **separate Python venv**. No code dependency on mt-scraper's repo — the engine re-defines a minimal `InboundSocialPost` model (the fields it actually uses), which decouples the two projects.
- **One container per logical service** initially — the whole engine can run as a single process during development, then be split if any one stage becomes a bottleneck.
- **Environment variables** mirror mt-scraper's `.env` style (`REDIS_HOST`, `REDIS_PORT`, plus engine-specific `WEIGHTS_FILE`, `WATCHLIST_FILE`, `ALERT_TELEGRAM_TOKEN`).

---

## Phased build order

So I don't try to build everything at once.

1. **Phase 1 — Plumbing.** Stream consumers + state store + a fake scorer that always emits `HOLD`. Verify the full pipeline runs end-to-end against live `mt-scraper` data. Health endpoint up.
2. **Phase 2 — Real sentiment.** VADER tier only. Get sentiment averages flowing into the state store.
3. **Phase 3 — Real scoring.** Wire up the composite scorer + decision mapper with hand-picked weights. Decisions start flowing to `decisions:raw`.
4. **Phase 4 — Risk gate + cooldowns.** Filter out garbage decisions.
5. **Phase 5 — FinBERT tier + manipulation detector.** Quality improvements.
6. **Phase 6 — Backtest framework.** Replay historical `social:raw` + `market:raw` against the engine, compare decisions to actual price outcomes, tune weights.
7. **Phase 7 — Paper executor (separate repo/module).** Subscribe to `decisions:raw`, simulate trades, track P&L.
8. **Phase 8 — Live executor.** Only after weeks of paper-trading look reasonable.

---

## Open decisions

Things I haven't locked in — flagging so I (or a future model) revisits these explicitly:

- **Target exchange for the eventual executor.** Binance (per the original plan) or a Solana DEX (matches the watchlist, supports JUP/BONK/WIF/etc.)? Or both, picking per-ticker? Decision can wait until phase 7 but informs which tickers are worth scoring.
- **Sentiment model hosting.** FinBERT local (free, ~500MB RAM, CPU is fine) vs. an inference API. Default: local.
- **Manipulation detector.** Build now or punt? Default: punt to Phase 5, but reserve the `manipulation_flag` field from day one so the scorer doesn't need a schema change later.
- **Multi-replica deployment.** Probably overkill at first. Engine runs as a single process, scales to multiple if load demands.
- **Backtest data store.** Postgres or just keep replaying the live streams? Postgres is the right answer long-term (per `crypto_trading_bot_plan.md` Component 4), but Phase 1–4 can get by without it.
- **Watchlist shared with mt-scraper?** Probably yes — same `config/watchlist.yaml` shape, possibly even symlinked or fetched at startup. Avoids drift between "what the scraper collects" and "what the engine scores."

---

## What this engine does NOT do

So I don't look for these in the wrong repo:

- It doesn't scrape. mt-scraper does that.
- It doesn't place orders. The executor (future) does that.
- It doesn't manage positions or compute P&L. The executor does that.
- It doesn't store the full history of every post — it consumes a stream and keeps rolling-window state. Long-term storage is the archiver's job.
- It doesn't have a fancy UI. There's an HTTP API and Redis; build a dashboard separately if you want one.

---

## Glossary (only the bits not already in `mt_scraper_explained.md`)

- **Consumer group** — a Redis Streams construct that lets multiple consumers split a stream's messages between themselves with at-least-once delivery. Both mt-scraper and the engine use `sentiment-engine` as the group name on `social:raw` and `market:raw`.
- **FinBERT** — a BERT model fine-tuned on financial text. Better than VADER at understanding "JUP is mooning" vs. "JUP is overbought."
- **Confluence** — multiple independent signals agreeing. If Twitter, Telegram, AND the price chart all turn positive at the same time, the signal is stronger than any one of them alone.
- **Cooldown** — a short window after emitting a decision during which the same decision (same ticker, same direction) is suppressed. Prevents noisy duplicates.
- **Composite score** — the single weighted number the engine reduces all evidence to. Easier to threshold and to reason about than juggling many signals at decision time.
