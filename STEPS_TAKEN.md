# Steps Taken — mt-engine (Phase 1 build log)

Companion to mt-scraper. Phase 1 = "Plumbing": consume `social:raw` and `market:raw`,
maintain per-ticker state, stub scorer + decision mapper + risk gate, publish HOLD
decisions to `decisions:raw`, expose /healthz. No sentiment models, no rolling windows.

## 1. Scaffolding

- `pyproject.toml` — Python >=3.10, runtime deps (`redis[hiredis]`, `aiohttp`,
  `pydantic-settings`, `pyyaml`, `python-dotenv`); dev deps (`pytest`,
  `pytest-asyncio`, `fakeredis[lua]`, `ruff`). Mirrors mt-scraper's style.
- `Makefile` with `install/dev/test/lint/run/docker-{up,down,build}/redis-cli/clean`.
  `redis-cli` target proxies into the existing `mt-scraper-redis-1` container.
- `Dockerfile` — `python:3.11-slim`, installs from `pyproject.toml`,
  healthcheck hits `:8082/healthz`.
- `docker-compose.dev.yml` — single `engine` service that **reuses** the existing
  Redis by attaching to the external network `mt-scraper_default`. No second
  Redis is spun up. Sets `REDIS_HOST=mt-scraper-redis-1`, publishes 8082.
- `.env.example` + `.gitignore`.
- `config/watchlist.yaml` — copied from `watchlist.yaml.reference` (30 tickers).
  Phase 1 only reads the list of symbols; aliases/context_keywords/mint_address
  are extractor concerns and ignored here.

## 2. Settings + data contracts

- `config/settings.py` — `EngineSettings` (pydantic-settings) with nested
  `RedisSettings`. Loads `REDIS_HOST/PORT/PASSWORD/DB`,
  `WATCHLIST_FILE`, `SCORING_INTERVAL_SECONDS`, `HEALTH_PORT`, `LOG_LEVEL`.
  Custom `__init__` to force nested sub-class instantiation (same workaround
  mt-scraper uses so flat env vars like `REDIS_HOST` resolve correctly without
  a `REDIS__HOST` double-underscore prefix).
- `src/models/inbound.py` — `InboundSocialPost` and `InboundMarketSnapshot`
  dataclasses with only the fields the engine actually uses (per ARCHITECTURE.md
  "Data contracts"). Each has a `from_json(raw)` classmethod that parses the
  scraper's payload shape (market snapshot fields live in `raw_metadata`).
- `src/models/decision.py` — `Action` enum, `ScoreComponents`,
  `DecisionContext`, `RiskGate`, `Decision`. `Decision.to_json()` emits the
  exact shape from ARCHITECTURE.md's "Output" data contract.
- `src/redis_client.py` — `build_redis_client(settings)`; same pattern as
  mt-scraper, `decode_responses=False`.
- `src/logging_config.py` — single-line JSON formatter via stdlib `logging`
  (no `print`, no third-party logger). Matches mt-scraper's format string.
- `src/watchlist.py` — `load_tickers(path)` → sorted list of symbols.

## 3. State store

- `src/state/store.py` — `TickerStateStore` keyed `engine:state:{ticker}`
  (Redis hash per ticker, matching the namespace convention).
  Methods:
    - `record_social_mention(ticker, source)` — `HINCRBY mentions:{source} 1` and
      `mentions:total 1`, plus `last_social_at` timestamp.
    - `record_market_snapshot(ticker, snap)` — writes only the fields present
      on the snapshot (skips nulls).
    - `record_decision(ticker, action, ts)` — `last_decision` + `last_decision_at`.
    - `get_snapshot(ticker)` — `HGETALL`, returns a `{str: str}` dict.
  Rolling windows / z-scores explicitly deferred to Phase 2+.

## 4. Health + heartbeats

- `src/health/heartbeat.py` — `HeartbeatEmitter`, writes
  `engine:heartbeat:{component}` keys with a TTL (90s default) so absence of a
  key in Redis automatically signals component death.
- `src/health/server.py` — `aiohttp` server on port 8082, `GET /healthz`.
  Reads heartbeats for the four expected components
  (`social-consumer`, `market-consumer`, `scorer`, `publisher`) and reports
  per-component status + last-heartbeat age. Returns 503 if any component is
  missing or stale (>30s). Same pattern as mt-scraper's `/health` endpoint.

## 5. Stream consumers

- `src/consumers/base.py` — `StreamConsumer`, one per stream. Joins consumer
  group `sentiment-engine` (creates it idempotently — BUSYGROUP is swallowed
  to be safe even though mt-scraper already creates it), does
  `XREADGROUP COUNT 100 BLOCK 1000`, dispatches each entry to a handler,
  ACKs on success. The wire format is `{"data": <json string>}` per
  mt-scraper's publisher.
    - Exposes `read_once()` so tests can drive a single iteration without
      starting the infinite loop (fakeredis ignores `BLOCK`, which would otherwise
      cause uncancellable tight-spinning under test).
    - On an empty read, the loop calls `asyncio.sleep(0)` for cancellability.
    - Heartbeat every 15s with `{processed, stream}` details.
- `src/consumers/social.py` — `SocialMessageHandler` deserialises into
  `InboundSocialPost`, filters tickers against the watchlist, calls
  `store.record_social_mention(ticker, source)`.
- `src/consumers/market.py` — `MarketMessageHandler` deserialises into
  `InboundMarketSnapshot` and calls `store.record_market_snapshot(ticker, snap)`.

## 6. Stub scorer + decision mapper + risk gate

- `src/scoring/scorer.py` — `StubScorer.score()` always returns `0.0` with
  empty components. Real signals arrive in Phase 2+.
- `src/scoring/decision_mapper.py` — pure `map_score_to_action(score)` with
  the thresholds from ARCHITECTURE.md (`>0.7 STRONG_BUY`, `>0.4 BUY`,
  `<-0.4 SELL`, `<-0.7 STRONG_SELL`, else HOLD). Boundary scores (0.7, 0.4,
  -0.4, -0.7) fall into the *less aggressive* bucket per the strict-greater-than
  spec.
- `src/scoring/risk_gate.py` — `RiskSanityGate` — Phase 1 passthrough.
  Only active rule: suppress HOLD when previous decision for the same ticker
  was also HOLD. Returns `GateResult(publish, action, risk_gate)`.

## 7. Decision publisher + scoring loop

- `src/publisher/publisher.py` — `DecisionPublisher` does
  `XADD decisions:raw * data <json> MAXLEN ~100000`.
- `src/scoring/loop.py` — `ScoringLoop` runs every
  `SCORING_INTERVAL_SECONDS` (default 10), iterating each watchlist ticker:
  read state, score, map, run gate, publish on success, record the decision
  back into the state hash. Emits scorer + publisher heartbeats at end of each
  tick. The `social_post_count_15m` field carries the cumulative count for
  now (rolling windows are Phase 2+); the JSON shape stays per-spec.

## 8. Entrypoint

- `src/__main__.py` — `python3 -m src` builds Redis client, state store,
  heartbeat, publisher, gate, scorer, two consumers, scoring loop, health
  server. Creates one `asyncio.Task` per component and waits on a SIGINT/SIGTERM
  event. Cancels all tasks and closes Redis on shutdown.

## 9. Tests (22 total — all green)

- `tests/conftest.py` — `redis_client` fixture backed by
  `fakeredis.aioredis.FakeRedis(decode_responses=False)`.
- `tests/test_social_consumer.py` — publishes a social entry, calls
  `consumer.read_once()`, verifies `mentions:twitter == "1"`. Second test
  verifies unknown tickers are silently no-op'd (entry still ACK'd).
- `tests/test_market_consumer.py` — publishes a dexscreener snapshot, verifies
  all market fields land in the state hash with the expected stringified values.
- `tests/test_publisher.py` — round-trip XADD then XRANGE; asserts the JSON
  shape exactly matches ARCHITECTURE.md's "Output" schema.
- `tests/test_decision_mapper.py` — `parametrize` of 12 score values across
  all five buckets including the exact boundary points.
- `tests/test_risk_gate.py` — first HOLD publishes, second consecutive HOLD
  is suppressed, BUY-after-HOLD publishes, BUY-after-BUY still publishes
  (Phase 1 doesn't enforce non-HOLD cooldowns).
- `tests/test_health_server.py` — bootstraps the aiohttp server on an
  `unused_tcp_port`, hits `/healthz`. Asserts 503/`degraded` when no
  heartbeats; 200/`healthy` once all four components have heart-beat.

```
$ python3 -m pytest tests/ -v
... 22 passed in 0.17s
```

## 10. End-to-end verification against live mt-scraper streams

Existing `mt-scraper-redis-1` container is up on port 6379 with 25 social
entries and 18 market entries already buffered, plus the `sentiment-engine`
consumer group pre-created on both streams.

Launched `python3 -m src`. Within seconds:

- Engine logged `Loaded 30 tickers`, `Redis connected to localhost:6379`,
  `Health server on :8082`, `Started 3 engine tasks`.
- First scoring tick produced 30 HOLD decisions (one per watchlist ticker).
- `redis-cli XLEN decisions:raw` → 30; second tick stays at 30 (duplicate-HOLD
  suppression confirmed live).
- `redis-cli XREVRANGE decisions:raw + - COUNT 1` → well-formed JSON matching
  the ARCHITECTURE.md schema (id, ticker, timestamp, action, confidence,
  composite_score, components, context, reasons, risk_gate).
- `redis-cli HGETALL engine:state:JUP` → market fields populated
  (`latest_price_usd=0.1913`, `volume_24h`, `liquidity_usd`, `buy_sell_ratio`),
  plus `last_decision=HOLD` and `last_decision_at`.
- `redis-cli HGETALL engine:state:BTC` → social mentions populated
  (`mentions:telegram=2`, `mentions:total=2`, `last_social_at`).
- `curl :8082/healthz` → `{"status":"healthy"}` with every component reporting
  a recent heartbeat age (1–7s).

Engine shut down cleanly via SIGTERM.

## Out of scope (Phase 1) — deferred

VADER / FinBERT / LLM sentiment tiers, rolling-window math + velocity z-score,
manipulation detector, backtesting, executor, Postgres archival, Telegram
alerts. Reserved field stubs (`manipulation_penalty`, etc.) are in the
component schema so adding them later doesn't require a schema change.

---

# Phase 2 — Real sentiment (VADER tier)

Goal: every social post that survives the watchlist filter gets a VADER
`compound` score, drops if clearly neutral, and contributes to
weighted rolling-window sentiment per ticker. Composite scorer stays a
stub returning 0.0 — wiring sentiment into the *decision* is Phase 3.

## 1. Dependency + data contract

- `pyproject.toml` — added `vaderSentiment>=3.3.2`. Rule-based, no model
  download, no GPU. Limitations on crypto slang ("moon", "rekt", emoji)
  are expected and will be fixed by FinBERT in Phase 5.
- `src/models/inbound.py` — `InboundSocialPost` gains `author_credibility:
  float = 0.5`. Parser accepts both `author.credibility` (the spec sample
  wording) and `author.credibility_score` (what mt-scraper actually
  publishes), defaulting to 0.5 when absent.
- `src/models/scored.py` — new `ScoredPost` dataclass: `post_id`,
  `tickers`, `sentiment`, `confidence`, `model_used`, `credibility`,
  `source`, `scored_at`. `to_json()` matches the shape archived to
  `social:scored`.

## 2. VADER scorer

- `src/sentiment/vader.py` — `VaderScorer.score(post)` calls
  `SentimentIntensityAnalyzer.polarity_scores(body)` and returns a
  `ScoredPost`. `sentiment = compound`, `confidence = |compound|`,
  `model_used = "vader"`.
- `NEUTRAL_THRESHOLD = 0.1` and `is_neutral(s)` for the
  "strict interior" filter: `-0.1 < s < 0.1` is dropped. Boundary
  values themselves (±0.1) survive — strict-interior matches the way
  ARCHITECTURE.md phrases it.

## 3. Per-ticker sentiment state

- `src/state/store.py` — new sorted set `engine:sentiment:{ticker}`
  with `score = timestamp_ms` and `member = JSON {"s","w","id"}`
  (sentiment, credibility weight, post_id). post_id-in-member makes
  duplicate XACK retries idempotent (ZADD same string = no-op).
- `record_sentiment(ticker, sentiment, weight, post_id, now_ms=None)`
  — `ZADD` + `ZREMRANGEBYSCORE` to evict entries older than 1h *from
  the writing post's timestamp*.
- `compute_sentiment_windows(ticker, now_ms=None) -> SentimentWindows`
  — single `ZRANGEBYSCORE` pulls the 1h slice; bucketed in Python into
  5m / 5–10m (for momentum) / 15m / 1h.
- Averages are credibility-weighted: `sum(s_i*w_i) / sum(w_i)`. If all
  weights are zero, falls back to unweighted mean so the signal isn't
  silently lost when credibility data is missing.
- Momentum is `avg_5m - avg(prior 5–10m bucket)`, but only when **both**
  halves have data — otherwise 0.0. Without this guard, a single new
  mention after an hour of silence would read as "huge jump from rest"
  and dwarf real movement.
- `refresh_sentiment(ticker, now_ms=None)` recomputes and writes the
  hash fields `sentiment_avg_{5m,15m,1h}`, `sentiment_momentum_5m`,
  `mention_count_{5m,15m,1h}` in one `HSET`.

## 4. Pipeline wiring

- `src/publisher/scored.py` — new `ScoredPostPublisher` does
  `XADD social:scored * data <json> MAXLEN ~100000`. Same shape as
  `DecisionPublisher` so the wire format stays consistent.
- `src/consumers/social.py` — handler now takes `scorer` and
  `scored_publisher`. Order of operations per post:

      deserialize → watchlist filter → VADER score → neutral filter
        → for each ticker: record_sentiment + record_social_mention
          + refresh_sentiment (write fresh hash fields)
        → XADD social:scored

  Posts with no watchlist ticker, or with `|compound|<0.1`, are
  dropped **before** any state-store side effect — consumer still
  ACKs so the entry doesn't reappear via XPENDING.
- For multi-ticker posts, the same whole-post sentiment is attributed
  to each ticker. Per-ticker attribution is a Phase 5 (FinBERT) problem.
- `src/__main__.py` wires the new `VaderScorer` and
  `ScoredPostPublisher` into the consumer.

## 5. Decision context surfaces the new fields

- `src/models/decision.py` — `DecisionContext` gains
  `sentiment_avg_5m`, `sentiment_avg_1h`, `sentiment_momentum_5m`,
  `mention_count_5m`, `mention_count_1h`. Existing
  `social_post_count_15m` and `avg_sentiment_15m` are now populated
  from the rolling window (replacing Phase 1's cumulative
  stand-ins).
- `src/scoring/loop.py` — each tick calls `refresh_sentiment(ticker)`
  *before* reading the state hash, so eviction-driven decay is visible
  even when no new posts have arrived since the last tick.

## 6. Tests (36 total — all green)

New / updated test files:

- `tests/test_vader_scorer.py` — bullish text > 0.5, bearish < -0.5,
  bland text passes the neutral filter, credibility propagates,
  `is_neutral` boundary behavior.
- `tests/test_sentiment_state.py` — fully deterministic via injected
  `now_ms`:
    - sorted-set entry shape (score, member JSON keys)
    - rolling-window math at five known offsets, hand-verified
      5m/15m/1h averages and 5m momentum
    - 1h eviction on next write
    - credibility weighting drags the average toward the credible
      author when opposing-sentiment posts have very different weights
    - `refresh_sentiment` writes correct hash fields
    - inclusive boundary at the 5m edge
- `tests/test_multi_ticker_attribution.py` — `[BTC, JUP]` post hits
  both `engine:state:BTC` and `engine:state:JUP` with the same
  sentiment value; off-watchlist tickers in the same post are
  dropped from the ScoredPost.tickers list.
- `tests/test_social_consumer.py` — rewritten:
    - end-to-end bullish post lands on `social:scored` + populates
      the new state hash fields
    - unwatched-ticker post is dropped (still ACK'd, no scored emission)
    - neutral post is dropped before any state-store write

```
$ python3 -m pytest tests/ -v
... 36 passed in 0.31s
```

## 7. End-to-end against live mt-scraper Redis

Injected two synthetic posts into the live `social:raw`:

- `test:phase2:JUP:1` — twitter, body "...super bullish breakout...",
  credibility 0.85
- `test:phase2:BTC:1` — reddit, body "...absolutely terrible, worst
  crash...", credibility 0.6

Ran `python3 -m src` for ~14s. Results:

- `XLEN social:scored` → 2. Both entries well-formed ScoredPost JSON:
  - JUP: `sentiment=0.8971`, `model_used=vader`, `credibility=0.85`
  - BTC: `sentiment=-0.9585`, `model_used=vader`, `credibility=0.6`
- `HGETALL engine:state:JUP` →
  `sentiment_avg_5m=0.897100`, `mention_count_5m=1`, plus all the
  Phase 1 market fields preserved.
- `HGETALL engine:state:BTC` →
  `sentiment_avg_5m=-0.958500`, `mention_count_5m=1`.
- `decisions:raw` stayed at 30 — composite scorer still 0.0 → HOLD →
  duplicate-HOLD gate suppresses. Cleared `last_decision` for JUP and
  re-ran briefly: the fresh JUP decision now carries the new fields
  in its `context` block (`avg_sentiment_15m=0.8971`,
  `sentiment_avg_5m=0.8971`, `mention_count_5m=1`,
  `source_breakdown.twitter=1`).
- `GET /healthz` → 200 / `healthy`, all four components heart-beating.

## Out of scope (Phase 2) — deferred

FinBERT / LLM tiers (Phase 5), velocity z-score (Phase 3 — needs
historical baseline), composite scoring with real weights (Phase 3),
risk-gate additions, manipulation detection, backtesting. Sentiment
data now flows into the state store and the decision context; Phase 3
will wire it into the score.

---

# Phase 3 — Real scoring

Goal: kill the stub scorer, wire up the composite formula with real
signals (sentiment, velocity z-score, price momentum, source confluence,
manipulation penalty placeholder), and start emitting real BUY / SELL /
HOLD decisions to `decisions:raw`.

## 1. Market feature rolling window

- `src/state/store.py` — on each `record_market_snapshot(ticker, snap)`,
  the snapshot is ZADD'd to `engine:market:{ticker}` (sorted set, score =
  timestamp_ms, member = JSON `{price_usd, volume_24h, liquidity_usd,
  buy_sell_ratio}`). ZREMRANGEBYSCORE evicts entries older than 1h.
- New `compute_market_windows(ticker)` reads the sorted set with
  ZRANGEBYSCORE over the 1h window, identifies the latest entry as
  "current" and finds the oldest entry at/before the 5m and 1h cutoffs
  as anchors. Returns `MarketWindows` dataclass with `price_change_5m`,
  `price_change_1h`, `latest_price_usd`, `latest_volume_24h`,
  `latest_liquidity_usd`, `latest_buy_sell_ratio`.
- `refresh_market(ticker)` recomputes and writes `price_change_5m` /
  `price_change_1h` to the state hash.
- Returns `None` for any change when there's only a single snapshot
  (no anchor) — the scorer treats `None` as 0 so missing market data
  doesn't punish or reward a ticker.

## 2. Velocity z-score signal

- `src/scoring/scorer.py` — `_velocity_zscore(count_5m, count_1h)`:
    - `baseline_rate = count_1h / 12`  (expected per-5m bucket)
    - Short-circuits to 0 when `baseline_rate < 1.0` (the
      `VELOCITY_BASELINE_FLOOR`), preventing false spikes from a single
      new mention against zero history.
    - Otherwise: `z = (count_5m - baseline_rate) / sqrt(max(baseline_rate, 1.0))`
      (Poisson approximation).
- The scorer computes `velocity_signal = tanh(z / 3)` — z=3 saturates at
  ~0.995, calibrated so only genuine bursts saturate.
- `velocity_zscore` is persisted back to the state hash on each tick
  for observability.

## 3. Source-confluence bonus

- `src/state/store.py` — `record_sentiment()` now accepts a `source`
  parameter. When provided, the post is ZADD'd to both the aggregate
  `engine:sentiment:{ticker}` and a per-source sorted set
  `engine:sentiment:{ticker}:{source}` (same shape, same 1h eviction).
- `compute_source_breakdown(ticker)` iterates KNOWN_SOURCES
  (`twitter`, `telegram`, `reddit`), pulls the 5m window from each
  per-source set, computes count + weighted-mean sentiment per source.
  Returns `SourceCounts` dataclass.
- `refresh_source_breakdown(ticker)` writes `source_breakdown_5m` (JSON
  of counts) and `source_sentiment_5m` (JSON of per-source averages)
  to the state hash.
- `src/scoring/scorer.py` — `_confluence_bonus(state)` reads the two
  JSON fields: if ≥2 sources have `count_5m > 0` AND all active sources'
  sentiment signs agree, returns `±0.10` (sign matches sentiment).
  Otherwise 0.

## 4. Manipulation penalty

- Left as `0` — the manipulation detector is Phase 5.
- The scorer reads `manipulation_penalty` from the state hash (defaulting
  to 0.0) and subtracts `w5 * manipulation_penalty` from the composite.
- Phase 5 only needs to write `manipulation_penalty` to the hash;
  the scorer already applies it.

## 5. Real composite scorer

- `src/scoring/scorer.py` — `CompositeScorer` replaces the old stub.
  Formula (per ARCHITECTURE.md):

      score = w1 * tanh(sentiment_avg_15m * 2)
            + w2 * tanh(velocity_zscore / 3)
            + w3 * tanh(price_change_5m * 20)
            + w4 * confluence_bonus
            - w5 * manipulation_penalty

  Each signal is soft-clipped via `tanh` to ~[-1, 1]. Final score
  clipped to [-1, 1] as a safety net.
- Returns `ScoreResult` with `score`, `raw_score` (pre-clip),
  `components` (ScoreComponents), `reasons`, `velocity_zscore`,
  `price_change_5m`.

## 6. Weights config

- `config/weights.yaml` — `w1_sentiment: 0.30`, `w2_velocity: 0.25`,
  `w3_price_momentum: 0.30`, `w4_confluence: 0.10`,
  `w5_manipulation: 0.05`.
- `src/scoring/weights.py` — `ScoringWeights` frozen dataclass with
  `from_yaml(path)` classmethod using `yaml.safe_load`. Falls back
  to the same defaults if a key is missing.
- Loaded at startup in `__main__.py`, logged for visibility.

## 7. Decision components in output

- `src/models/decision.py` — `ScoreComponents` gains
  `raw_score_before_clip`. `DecisionContext` gains
  `sentiment_avg_5m`, `sentiment_avg_1h`, `sentiment_momentum_5m`,
  `mention_count_5m`, `mention_count_1h`.
- `src/scoring/loop.py` — `_context_from_state()` populates all
  context fields from the state hash, including `source_breakdown`
  (parsed from the JSON field) and `price_change_5m` (from the
  scorer result).
- `_reasons()` generates human-readable tags based on signal
  thresholds: `positive_sentiment_momentum`,
  `velocity_spike`, `price_breaking_5m_high`,
  `cross_source_bullish`, `manipulation_flag`, etc.

## 8. Decision mapper alignment

- `src/scoring/decision_mapper.py` — thresholds: `>= 0.7` STRONG_BUY,
  `>= 0.4` BUY, `<= -0.4` SELL, `<= -0.7` STRONG_SELL, else HOLD.
  Boundary values land in the more aggressive bucket (e.g., exactly 0.7
  → STRONG_BUY), matching the prompt's explicit test expectation:
  "0.69 → BUY, 0.70 → STRONG_BUY, 0.71 → STRONG_BUY".
- Tests cover all boundary values and both sides symmetrically.

## 9. Scoring loop updates

- `src/scoring/loop.py` — each tick now calls:
    1. `refresh_sentiment(ticker)` — recompute windowed averages
    2. `refresh_market(ticker)` — recompute price deltas
    3. `refresh_source_breakdown(ticker)` — recompute per-source counts
    4. `get_snapshot(ticker)` — read the full state hash
    5. `scorer.score(ticker, state)` — compute composite
    6. Persist `velocity_zscore` and `composite_score` to state hash
    7. Map → gate → publish

## 10. Tests (63 total — all green)

New / updated test files:

- `tests/test_composite_scorer.py` — 13 tests:
    - Velocity z-score: Poisson approximation math, short-circuit
      when no history, negative when below baseline
    - Sentiment-only score, all-five-component score, extreme-input clipping
    - Confluence: 1 source → 0, 2 agreeing positive → +0.1, 2 agreeing
      negative → -0.1, 2 disagreeing → 0
    - Manipulation penalty delta test
    - Reasons populated for dominant signals
    - Missing price_change treated as zero
- `tests/test_market_state.py` — 5 tests:
    - Sorted set entry written on record_market_snapshot
    - Eviction drops entries older than 1h
    - price_change_5m matches hand-calc with known anchor
    - Single snapshot → price_change is None
    - refresh_market writes hash fields
- `tests/test_scoring_loop.py` — 2 tests:
    - Full tick produces populated decision (components, context, reasons)
    - Components sum to score (w-weighted recomposition matches
      composite_score)
- `tests/test_source_breakdown.py` — 3 tests:
    - Per-source sentiment writes to dedicated zset
    - compute_source_breakdown_5m with known entries
    - refresh_source_breakdown writes hash fields
- `tests/test_decision_mapper.py` — updated to 16 parametrized cases
  covering all boundaries explicitly including 0.69/0.70/0.71 and
  -0.69/-0.70/-0.71.

All 63 tests pass (including all Phase 1 + Phase 2 tests):

```
$ python3 -m pytest tests/ -v
... 63 passed in 0.39s
```

## 11. End-to-end against live mt-scraper Redis

Injected synthetic posts into `social:raw`:
- 25 strongly-bullish JUP posts (twitter + telegram) with VADER
  compound ≈ 0.85
- 18 strongly-bearish SOL posts (twitter + telegram + reddit) with
  VADER compound ≈ -0.98
- 1 JUP market snapshot (price=0.92, liquidity=$2.4M, volume=$8.5M)
- 1 SOL market snapshot (price=$148.5, liquidity=$50M, volume=$250M)

Ran `python3 -m src`. After the first scoring tick:

- `XLEN decisions:raw` → 30 (one per watchlist ticker).
- **2 non-HOLD decisions** in the stream:
    - **JUP → BUY** (score=0.4076): `sentiment_signal=0.9997`,
      `confluence_bonus=+0.10` (cross-source bullish — twitter +
      telegram), reasons=`["positive_sentiment_momentum",
      "cross_source_bullish"]`.
    - **SOL → SELL** (score=-0.4239): `sentiment_signal=-0.9999`,
      `confluence_bonus=-0.10` (cross-source bearish — twitter +
      telegram + reddit), reasons=`["negative_sentiment_momentum",
      "cross_source_bearish"]`.
- Both decisions have fully populated `components` (all 6 fields),
  `context` (all 12 fields incl. source_breakdown), and `reasons`.
- `HGETALL engine:state:JUP` shows:
    - `velocity_zscore`, `composite_score`, `source_breakdown_5m`,
      `source_sentiment_5m`, `price_change_5m` (via market sorted set),
      plus all Phase 1+2 fields preserved.
- `curl :8082/healthz` → `{"status":"healthy"}`, all four components
  reporting recent heartbeat ages (1–4s).
- Engine shut down cleanly on SIGTERM.

## Out of scope (Phase 3) — deferred

FinBERT / LLM tiers (Phase 5), manipulation detector (Phase 5 — the
`manipulation_penalty` field is wired but stays 0), real risk gate
filters (Phase 4 — liquidity floor, cooldown, price-gap, daily quota),
backtesting (Phase 6), executor (Phase 7-8). Decisions are now real
but unfiltered — Phase 4 will clean up the noise.

---

# Phase 4 — Risk / sanity gate

Goal: turn the Phase 1 thin-passthrough gate into a real filter so the
noisy BUY/SELL stream Phase 3 emits gets downgraded to something
defensible. Per ARCHITECTURE.md's "Risk / sanity gate" component.

**Starting state.** Some of Phase 4 had already been scaffolded:
`config/risk.yaml`, `src/scoring/risk_config.py` (Pydantic), and a fully
rewritten `src/scoring/risk_gate.py` existed — but its dependencies were
never finished, so nothing was wired up and the suite would have broken
had the gate been called. This session completed the wiring.

## 1. Config (already present, verified)

- `config/risk.yaml` — `min_liquidity_usd: 50000`, `cooldown_minutes: 15`,
  `max_daily_decisions_per_ticker: 20`, `max_price_gap_pct: 10.0`.
- `src/scoring/risk_config.py` — `RiskConfig` (Pydantic `BaseModel`,
  frozen, `extra=ignore`) with `from_yaml(path)`. Missing keys fall back
  to the documented defaults; an absent file never crashes startup.
- `config/settings.py` — added `risk_file: str = "config/risk.yaml"`.

## 2. The gate itself (`src/scoring/risk_gate.py`, already written)

`RiskSanityGate(redis, store, config)` exposes
`async evaluate(ticker, action, state, now_ms) -> GateResult`. Checks run
in order, but only when the incoming action is non-HOLD (a HOLD passes
trivially with `passed=True, checks_failed=[]`):

1. **Liquidity floor** — `state["liquidity_usd"] < min_liquidity_usd`
   → `liquidity_below_floor`.
2. **Manipulation flag** — `state["manipulation_flag"]` truthy
   → `manipulation_flagged`. Always false in Phase 4 (Phase 5 sets it);
   the read-path plumbing exists now.
3. **Price-gap sanity** — delegates to `store.compute_price_gap`; a gap
   `> max_price_gap_pct` in `< 60s` → `price_gap_exceeded`. The gap is
   computed (and WARN-logged) on **every** action, including HOLD, so
   data-quality issues are always visible.
4. **Cooldown** — same direction (BUY-family / SELL-family) as the last
   emitted non-HOLD within `cooldown_minutes` → `cooldown_active`.
5. **Daily quota** — Redis counter `engine:quota:{ticker}:{YYYY-MM-DD}`
   (26h TTL, self-cleaning) `>= max_daily_decisions_per_ticker`
   → `daily_quota_exceeded`. Quota is only **checked and consumed** when
   the decision would otherwise survive — a decision blocked for another
   reason does not eat the day's budget, and HOLDs never touch it.

Any failed check forces `HOLD`. Duplicate-HOLD suppression from Phase 1
is preserved on the *final* action (a genuine or downgraded HOLD isn't
republished when the previous decision was already HOLD), so a downgrade
is emitted exactly once per state transition rather than every tick.

## 3. Store additions (`src/state/store.py`)

The gate depended on two store methods that didn't exist yet:

- `compute_price_gap(ticker, now_ms)` — `ZREVRANGE` the two most recent
  `engine:market:{ticker}` entries; returns `(gap_pct, dt_seconds)` where
  `gap_pct` is the absolute percent change and `dt_seconds` the wall-clock
  gap. `None` when fewer than two snapshots, or prices unusable.
- `record_nonhold_decision(ticker, action, now_ms)` — stamps
  `last_nonhold_action` + `last_nonhold_at_ms` on the state hash. Kept
  separate from `record_decision` so the cooldown clock only resets on
  decisions that actually escaped the gate.

## 4. Decision contract (`src/models/decision.py`)

- `RiskGate` gained `checks_failed: list[str]`. A HOLD-as-HOLD →
  `passed=True, checks_failed=[]`; a downgrade → `passed=False,
  checks_failed=[...]`. `checks_run` always lists the full check set.
  `Decision.to_json()` already `asdict`s it, so the field flows out with
  no further change.

## 5. Loop wiring (`src/scoring/loop.py`)

The loop was still calling the **old** Phase 1 gate signature
(`gate.evaluate(ticker, action, last_decision)`, un-awaited). Fixed:

- Computes `now`/`now_ms` once per ticker, calls
  `await self.gate.evaluate(ticker, action, state, now_ms=now_ms)`.
- After publishing, when `gate_result.emitted_nonhold` is true, stamps
  the cooldown via `store.record_nonhold_decision(...)`.
- Decision id now derives from the same `now_ms` (dropped the redundant
  `time` import).

## 6. Entrypoint (`src/__main__.py`)

- Loads `RiskConfig.from_yaml(settings.risk_file)`, constructs
  `RiskSanityGate(redis_client, store, risk_config)`, logs the resolved
  thresholds at startup.

## 7. Observability — structured logging fix (`src/logging_config.py`)

Spec point 7 wants every downgrade logged with `ticker`,
`original_action`, `final_action`, `reasons_blocked`. The gate already
passed these via `extra=`, but the Phase 1 logger used a bare
`%(message)s` format string that **silently dropped all extras**. Replaced
`basicConfig` with a `JsonFormatter` that merges any non-reserved
`record.__dict__` keys (the `extra=` payload) into the JSON line, plus
`exc_info` when present. Now structured events actually surface, e.g.:

    {"...","msg":"risk gate blocked decision","ticker":"WIF",
     "original_action":"BUY","final_action":"HOLD",
     "reasons_blocked":["liquidity_below_floor"]}

The gate also increments `engine:gate:blocked:{reason}` per fired reason.

## 8. Tests (80 total — all green)

- `tests/test_risk_gate.py` — rewritten for Phase 4 (21 async tests over a
  real `TickerStateStore` on fakeredis, `now_ms` pinned for determinism):
    - Liquidity: below floor → HOLD; at/above → passes.
    - Cooldown: same-direction within window → blocked; opposite → passes;
      expired → passes.
    - Daily quota: 21st non-HOLD → blocked; HOLDs don't consume; a
      blocked-for-another-reason decision doesn't consume; counter rolls
      over at UTC midnight.
    - Price gap: >10% in <60s → HOLD; >10% over >60s → passes; <10% →
      passes.
    - Manipulation flag: true → HOLD; false → passes.
    - `risk_gate` populated for passthrough, clean-buy, and multi-reason
      downgrade cases.
    - `engine:gate:blocked:{reason}` counter increments in Redis.
    - Phase 1 duplicate-HOLD suppression still holds.
- `tests/test_scoring_loop.py` — updated to construct
  `RiskSanityGate(redis_client, store, RiskConfig())`.

```
$ python3 -m pytest tests/ -v
... 80 passed in ~0.6s
```

## 9. End-to-end verification

mt-scraper / its Redis were **not running** this session, so the live
10-minute / XLEN-delta comparison (success criterion 2a) could not be run
against real streams. Verified instead against a throwaway local Redis
(`redis:7-alpine`, port 6399) with a purpose-built injector,
`scripts/inject_phase4_demo.py`, which seeds three bullish tickers the
scorer wants to BUY but which differ only in what the gate sees:

- **JUP** — healthy $500k liquidity, clean price history → **BUY survives**
  (`risk_gate.passed=true, checks_failed=[]`), then subsequent ticks are
  downgraded to HOLD with `cooldown_active`.
- **WIF** — $8k liquidity (below floor) → **forced HOLD**,
  `checks_failed=["liquidity_below_floor"]` (success criterion 3).
- **BONK** — healthy liquidity but a +25% jump in 30s → **forced HOLD**,
  `checks_failed=["price_gap_exceeded"]`, WARN log
  `gap_pct=25.24, dt_seconds=30.0`.

Observed:
- Every blocked decision carried `risk_gate.passed=false` with ≥1
  `checks_failed` reason (criterion 2b).
- `redis-cli KEYS 'engine:gate:blocked:*'` →
  `price_gap_exceeded`, `liquidity_below_floor`, `cooldown_active`
  counters present and incrementing (criterion 2c).
- `engine:quota:JUP:2026-05-28` created after JUP's one surviving BUY.
- Structured downgrade events + price-gap WARNs rendered with all fields.
- Engine started, ran, and shut down cleanly via SIGTERM — no errors.

The synthetic run exercises every gate path and all the success criteria
that don't strictly require live mt-scraper data. Re-running criterion 2a
against live streams is a quick follow-up once mt-scraper is back up.

## Out of scope (Phase 4) — deferred

FinBERT / LLM tiers + manipulation detector (Phase 5 — the gate *reads*
`manipulation_flag` but nothing sets it yet), backtesting (Phase 6),
executor + portfolio-level risk / position sizing / stop-loss (Phase 7-8,
separate repo). The decision stream is now filtered: low-liquidity,
duplicate-direction, over-quota, manipulation-flagged, and bad-data
decisions are downgraded to HOLD before publish.

---

# Phase 5 — FinBERT tier + manipulation detector

Goal: extend the Phase 2 VADER pipeline with a Tier 2 transformer
(FinBERT) and an optional Tier 3 LLM, and build the manipulation
detector that sets the `manipulation_flag` Phase 4's risk gate already
reads. Two independent pieces — Part A (sentiment tiers) and Part B
(manipulation).

## Dependencies

- `pyproject.toml` — added `transformers>=4.40.0`, `torch>=2.0.0`
  (CPU build), `anthropic>=0.40.0`. All three are imported **lazily**
  inside their modules so the rest of the engine (and unit tests that
  mock them) never pays the import cost, and a VADER-only deployment
  stays possible.
- **First startup downloads FinBERT (~400MB) to `~/.cache/huggingface/`.**
  Documented in `.env.example`. CPU inference is fine; no GPU.

## Part A — FinBERT (Tier 2) and optional LLM (Tier 3)

### 1. FinBERT loader (`src/sentiment/finbert.py`)

- `FinBertScorer` loads `ProsusAI/finbert` once at construction
  (`AutoTokenizer` + `AutoModelForSequenceClassification`, `model.eval()`).
- Label order is read from `model.config.id2label` rather than
  hard-coded (ProsusAI/finbert is `{0:positive,1:negative,2:neutral}`,
  but reading it keeps us correct if that changes).
- `score_batch(texts) -> list[FinBertResult]` runs one forward pass over
  the whole batch (the batcher's hot path). Conversion per
  ARCHITECTURE.md: `sentiment = positive_prob - negative_prob`,
  `confidence = max(pos, neg, neu)`. `score(text)` is the single-text
  wrapper.
- **Deviation from the prompt's literal signature** (`score -> ScoredPost`):
  FinBERT operates on raw text and has no post metadata (id, tickers,
  credibility), so it returns a lightweight `FinBertResult`
  (sentiment + confidence + raw probabilities). The social handler
  attaches the FinBERT result to the `ScoredPost` it already built from
  the inbound post. Cleaner separation; the ScoredPost still carries the
  FinBERT sentiment.

### 2. Batching (`src/sentiment/batcher.py`)

- `FinBertBatcher` wraps `score_batch`. Callers `await submit(text)`;
  a single background task drains an `asyncio.Queue`: it **blocks for the
  first item** (starting the batch clock), then pulls more until the batch
  reaches `batch_size` (default 8) or `max_wait_seconds` (default 1.0s)
  elapses, runs the model in a **worker thread** (`asyncio.to_thread`, so
  CPU inference never blocks the event loop), and resolves each waiter's
  future. Failures propagate to every waiter in the batch.
- For batching to actually batch, the social consumer must have multiple
  posts in flight at once. Added a `concurrent` flag to `StreamConsumer`:
  when set, all entries from one `XREADGROUP` batch are dispatched via
  `asyncio.gather` (each still ACK'd individually on its own success)
  instead of one-at-a-time. `__main__` sets `concurrent=finbert_enabled`
  on the social consumer. Refactored the per-entry logic into
  `_process_entry` shared by both the sequential and concurrent paths.

### 3. Tier 2 escalation rule (`src/consumers/social.py`)

Pipeline is now:

    deserialize → watchlist filter → record mention (manipulation input)
      → VADER (Tier 1) → neutral-filter (drop)
      → FinBERT (Tier 2) [batched]   → LLM (Tier 3, optional)
      → per-ticker sentiment write + mention bump + refresh
      → XADD social:scored

- A post is FinBERT-scored iff it survived Tier 1 (non-neutral) AND
  mentions a watchlist ticker — both guaranteed by the time we reach the
  FinBERT step (watchlist filter runs first, neutral posts `return`
  early). VADER and FinBERT **both** run; FinBERT's score becomes
  `ScoredPost.sentiment`, and the original VADER compound is preserved
  as `ScoredPost.vader_sentiment` (new optional field on the dataclass,
  `None` when only VADER ran) for comparison / future blending.
- Whole-post sentiment is still attributed to every mentioned ticker
  (per-ticker FinBERT is explicitly out of scope).

### 4. Tier 3 LLM escalation (`src/sentiment/llm.py`)

- `LlmEscalator(client, redis, daily_cap, model)`. The **eligibility**
  decision lives in the social handler (flag on, FinBERT confidence
  < 0.6, `engagement_score > LLM_ESCALATION_ENGAGEMENT_THRESHOLD`);
  the escalator owns the **daily-cap accounting** and the **API call**
  so each is independently testable.
- Daily cap: Redis counter `engine:llm:calls:{YYYY-MM-DD}` (26h TTL,
  self-cleaning, same pattern as the gate's quota key). Over cap →
  `score` returns `None` and the caller keeps the FinBERT result.
- Uses Claude Haiku (`claude-haiku-4-5-20251001`) with a tight prompt
  asking for compact JSON `{sentiment, confidence, reason}`; response
  parsing is defensive (regex-extract the JSON object, clamp ranges,
  any failure → `None` so Tier 3 can never break the pipeline).
- `engagement_score` added to `InboundSocialPost` as
  `raw_score + reply_count + share_count` (the latter two are now
  parsed). Off by default (`LLM_ESCALATION_ENABLED=false`).

## Part B — Manipulation detector

### 5. Detector (`src/manipulation/detector.py`)

- `ManipulationDetector` runs as a background task
  (`interval_seconds`, default 60) scanning each watchlist ticker. For
  each it reads the last 5 minutes of *mentions* and applies three
  heuristics (flag if ANY fires):
    - **new_account_burst** — >`new_account_share_min` (0.5) of 5m
      mentions from authors with `credibility < new_account_credibility_max`
      (0.3), once 5m count exceeds `new_account_count_min` (10).
    - **text_similarity_cluster** — bucket mentions by normalized-text
      signature; flag if the largest bucket is >`text_similarity_share_min`
      (0.3) of the window, once count reaches `text_similarity_min_count`
      (5). Normalization: lowercase → strip punctuation → sort tokens →
      SHA1 (cheap, order/punct/case-invariant copy-paste detection).
    - **source_monoculture** — all 5m mentions from one source AND count
      > `source_monoculture_count_min` (20).
- `evaluate(ticker, now_ms=...)` is pure w.r.t. injected time and reads
  only the store, so Phase 6 can replay historical mentions through it
  (backtestable, as required).
- Emits its own `manipulation-detector` heartbeat for observability but
  is **not** a `/healthz`-gating component (kept the Phase 1 four).

### 6. Mention recording (`src/state/store.py`)

- New `record_mention(ticker, post_id, source, credibility, text_signature)`
  → ZADD `engine:mentions:{ticker}` (score=ts_ms, member=JSON of
  id/src/cred/hash), evicting entries older than 10 min (detector only
  looks back 5m; the slack bounds memory). Recorded for **every**
  watchlist mention *before* the neutral filter — manipulation is a
  function of posting behaviour, not sentiment. It lands on a separate
  key, so the Phase 2 "neutral post → no state-hash write" invariant
  still holds.
- `get_recent_mentions(ticker, window_ms)` — the detector's read path.

### 7. Flag + decay (`src/state/store.py`, `src/scoring/loop.py`)

- **Deviation reconciled:** the prompt says both "set `manipulation_flag`
  on `engine:state:{ticker}`" (point 5) *and* "use a Redis key with TTL,
  not a hash field, so expiration is automatic" (point 7). Point 7 wins:
  `set_manipulation_flag(ticker, reasons, ttl_seconds)` writes a TTL'd
  key `engine:manipulation:{ticker}` (JSON `{flag, reasons, set_at}`,
  default TTL 1800s). To keep the Phase 4 gate (which reads
  `state["manipulation_flag"]`) unchanged, the **scoring loop** reads the
  flag via `get_manipulation(ticker)` each tick and injects
  `manipulation_flag` + `manipulation_reasons` into the state dict before
  calling the gate. Logically per-ticker, physically auto-expiring.
- The gate's block log now surfaces the detector's `manipulation_reasons`
  alongside `reasons_blocked` so the logs show *why* (spec point 6).

### 8. Config

- New `config/manipulation.yaml` + `src/manipulation/config.py`
  (`ManipulationConfig`, Pydantic, `from_yaml`, missing keys → defaults).
  Holds the five thresholds the prompt listed plus three documented
  additions (`new_account_count_min`, `text_similarity_min_count`,
  `interval_seconds`) — the first two are the count floors the prompt's
  prose mentions ("count_5m > 10") but didn't put in the config block;
  the third is the scan cadence. `config/manipulation.dev.yaml` is a
  fast-cadence (3s) variant for live demos only.

## Settings + entrypoint

- `config/settings.py` — `finbert_enabled` (default True),
  `finbert_batch_size`/`finbert_batch_wait_seconds`,
  `llm_escalation_enabled` (default False) + threshold/cap/model/key,
  `manipulation_enabled` (default True), `manipulation_file`.
- `src/__main__.py` — builds + starts the FinBERT batcher (when enabled),
  the LLM escalator (when enabled, lazily importing `AsyncAnthropic`),
  and the manipulation detector task; wires all four into the social
  handler / task set; stops the batcher on shutdown.

## Tests (110 total — 109 pass + 1 heavy, skipped by default)

New files (`MT_ENGINE_SKIP_HEAVY=1` for default CI):

- `tests/test_finbert.py` — unit tests mock the transformer (real torch
  math, fake logits) to exercise the prob→sentiment/confidence
  conversion across positive/negative/neutral; plus one **heavy**
  integration test (`-k heavy`) that loads the real model and classifies
  three hand-picked sentences, skipped when `MT_ENGINE_SKIP_HEAVY=1`.
- `tests/test_finbert_batcher.py` — 8 simultaneous submits → exactly one
  batch of 8; 3 submits + timer → exactly one batch of 3; batch failure
  propagates to waiters.
- `tests/test_llm_escalation.py` — disabled (client None) never calls;
  enabled calls + parses JSON; daily cap reached → no call, counter
  increments + has TTL; unparseable response → None.
- `tests/test_social_tier_escalation.py` — VADER-neutral → no FinBERT
  call; off-watchlist → no call; non-neutral + ticker → FinBERT call and
  ScoredPost carries both `sentiment` (FinBERT) and `vader_sentiment`;
  Tier 3 fires only when enabled + FinBERT unsure + high engagement
  (four gating cases).
- `tests/test_manipulation_detector.py` — each heuristic in isolation
  (12-post new-account burst, 5 identical bodies, 25 single-source);
  mixed organic chatter → no flag; old mentions fall out of the 5m
  window; flag has a TTL and expires; `scan_all` counts; **Phase 4 gate
  reads the flag and forces HOLD** with `manipulation_flagged` +
  surfaced reasons.

```
$ MT_ENGINE_SKIP_HEAVY=1 python3 -m pytest tests/ -q
... 109 passed, 1 skipped in ~2.3s        # (full count incl. Phase 1-4)
$ python3 -m pytest tests/ -v -k heavy
... 1 passed                              # real FinBERT integration
```

(`src/` is ruff-clean; two pre-existing unused-import lints remain in
Phase 1/2 test files, untouched by this phase.)

## End-to-end against live mt-scraper Redis

`mt-scraper-redis-1` was up on localhost:6379 (35 `social:raw` + 20
`market:raw` entries, `sentiment-engine` group already drained to lag 0
by prior runs). Injected via new `scripts/inject_phase5_demo.py`:
5 varied bullish JUP posts (credible, multi-source) + a scripted BONK
pump (25 identical low-credibility telegram posts) + healthy-liquidity
market snapshots. Ran the engine with `SCORING_INTERVAL_SECONDS=5` and
`MANIPULATION_FILE=config/manipulation.dev.yaml` (3s scans). Results:

- **3a — both scores flow:** `social:scored` payloads carry
  `sentiment` (FinBERT) **and** `vader_sentiment`, e.g. a BONK shill
  post `model=finbert sentiment=0.4404 vader=0.8164` — FinBERT is
  visibly more conservative than VADER's lexicon score, which is the
  whole point of the tier.
- **3b — batching keeps up:** `XPENDING`/group lag on `social:raw` and
  `market:raw` stayed at **0** after processing the 30-post burst.
- **3c — manipulation fires:** `engine:manipulation:BONK` set with
  reasons `["new_account_burst","text_similarity_cluster",
  "source_monoculture"]`, TTL ~1798s. JUP (organic) stayed unflagged.
- **3d — gate blocks it:** the scorer wanted **BUY** for BONK
  (`composite_score=0.462`); the gate downgraded to **HOLD**
  (`risk_gate.passed=false`, `checks_failed=["manipulation_flagged"]`),
  logged `risk gate blocked decision … original_action=BUY
  final_action=HOLD manipulation_reasons=[…]`, and incremented
  `engine:gate:blocked:manipulation_flagged`. (decisions:raw initially
  showed nothing for BONK because stale `last_decision=HOLD` from prior
  runs triggered duplicate-HOLD suppression; clearing it surfaced the
  one published downgrade.)
- **4 — no leak:** RSS held flat at ~900MB (torch + FinBERT resident)
  across repeated samples over ~2 min; no errors in the log; clean
  SIGTERM shutdown ("Shutdown complete"). A full 30-min soak wasn't run
  in this session but memory was stable and the model stays loaded
  (nothing leaks per batch).

## Out of scope (Phase 5) — deferred

Backtesting (Phase 6 — FinBERT's `score_batch` and the detector's
time-injectable `evaluate` are designed to be replayable, so Phase 6 is
plumbing); per-ticker FinBERT attribution (whole-post sentiment still
goes to all mentioned tickers); executor / exchange (Phase 7-8); a
threshold-tuning UI. The sentiment pipeline now has all three tiers and
the manipulation flag is live end-to-end.

---

# Phase 6 — Backtest framework

Goal: replay historical Redis stream history through the same scoring,
mapping, and risk-gate logic used by the live engine, without consuming
from live groups, publishing to `decisions:raw`, or mutating
`engine:state:*`.

## 1. Historical replay loader

- `src/backtest/loader.py` — `HistoricalReplayLoader` reads
  `social:raw`, `social:scored`, and `market:raw` with `XRANGE` only.
- The loader merges all stream entries into a single timestamp-ordered
  event sequence, using payload timestamps when present and stream IDs as
  a fallback.
- Optional ticker filtering applies to both scraper-style
  `tickers_mentioned` payloads and scored-post `tickers` payloads.

## 2. Isolated replay state + engine

- `src/backtest/state.py` — `BacktestStateStore` subclasses
  `TickerStateStore` but rewrites every prefix to
  `engine:backtest:state:*` (`engine:backtest:state:{ticker}`,
  `engine:backtest:state:sentiment:*`,
  `engine:backtest:state:market:*`, etc.).
- `src/backtest/engine.py` — `BacktestReplayEngine` reuses:
  `CompositeScorer`, `map_score_to_action`, `RiskSanityGate`, and the
  existing decision/context models.
- Decisions are captured in memory and written into the JSON report only;
  no `DecisionPublisher` is used in backtest mode.
- Each run clears only `engine:backtest:*` keys before replay so identical
  inputs produce the same report ID and metrics.

## 3. Outcomes + metrics

- `src/backtest/outcomes.py` — `OutcomeCorrelator` looks up
  `market:raw` prices near T+5m, T+15m, and T+1h with a ±2 minute
  tolerance. BUY/SELL outcomes are classified as `good`, `bad`,
  `neutral`, or `stale`; HOLDs are counted but excluded from hit-rate.
- `src/backtest/metrics.py` — computes action counts, directional hit
  rate, fixed-fraction hypothetical return, per-ticker breakdown, and
  risk-gate block counts.
- Reports are persisted under `backtest_results/{run_id}.json`, with a
  one-screen stdout summary.

## 4. Weight sweep

- `src/backtest/sweep.py` — grid-sweeps `ScoringWeights`, reruns replay
  for each combination, ranks by hypothetical cumulative return, and
  writes a `sweep_*.json` leaderboard.
- Default grid is intentionally small and YAML-overridable via
  `--sweep-grid`.

## 5. CLI

- `python3 -m src.backtest` supports:

```
--start 2026-05-01T00:00:00Z
--end 2026-05-28T00:00:00Z
--ticker BTC,JUP,SOL
--weights config/weights.yaml
--sweep
--sweep-grid config/sweep.yaml
```

## 6. Safety tests

- `src/backtest/safety.py` centralizes explicit guards for the live
  decisions stream and live state prefix.
- Tests assert replay writes only `engine:backtest:*`, leaves a seeded
  `engine:state:JUP` hash untouched, and never creates `decisions:raw`.

## 7. Tests

Added:

- `tests/test_backtest_loader.py` — stream merge ordering and ticker
  filtering.
- `tests/test_backtest_outcomes_metrics.py` — outcome classification and
  known metrics math.
- `tests/test_backtest_engine_sweep_cli.py` — namespace isolation,
  scorer parity on identical state, deterministic weight-grid
  generation, CLI parsing, and safety guard behavior.

Verification:

```
$ python3 -m pytest tests/test_backtest_loader.py \
    tests/test_backtest_outcomes_metrics.py \
    tests/test_backtest_engine_sweep_cli.py -v
... 9 passed in 0.20s
```

Full-suite verification initially exposed a pre-existing FinBERT batcher
teardown hang after the failure-propagation test. Fixed by giving
`FinBertBatcher` its own single-worker executor and shutting it down in
`stop()` instead of relying on the event loop's default executor.

```
$ python3 -m pytest tests/ -v
... 119 passed, 1 warning in 6.77s
```

## 8. Live-history smoke

`redis-cli` is not installed in this environment, so live Redis was
checked through the CLI entrypoint. The sandbox needed elevated local
network permission for Redis access.

```
$ python3 -m src.backtest \
    --start 2026-05-21T00:00:00Z \
    --end 2026-05-28T00:00:00Z
Backtest run 1666dd43de1dcb18
Decisions: STRONG_BUY=0, BUY=0, HOLD=13, SELL=0, STRONG_SELL=0
Hit rate: n/a
Hypothetical cumulative return: 0.0000%
Risk blocks: {}
JSON report: backtest_results/1666dd43de1dcb18.json
```

Default 27-combination sweep also completed and wrote:

```
backtest_results/sweep_20260521000000_20260528000000.json
```

The live 7-day history available here generated only HOLD decisions, so
the requested 30-70% hit-rate sanity check is not meaningful on this
sample. The correlator is covered by deterministic unit tests with BUY
good/bad/stale cases.

---

# Session 2026-05-29 — Meme-coin tuning + configurable thresholds + live verification

Goal: get frequent BUY/SELL/HOLD calls for volatile Solana DEX meme coins.
All 128 tests passing at session start, engine running but emitting only
HOLDs because (a) social sentiment was zero (b) BUY threshold was 0.40 and
price-momentum signals maxed at ~0.17 without sentiment.

## 1. Configurable decision thresholds

- `config/settings.py` — added four fields:
    `decision_buy_threshold` (default 0.40),
    `decision_strong_buy_threshold` (0.70),
    `decision_sell_threshold` (-0.40),
    `decision_strong_sell_threshold` (-0.70).
  All loaded from env / `.env` via pydantic-settings.
- `src/scoring/decision_mapper.py` — `map_score_to_action()` already accepted
  an optional `DecisionThresholds` dataclass (reads from env via `from_env()`).
  No further change needed here.
- `src/scoring/loop.py` — `ScoringLoop.__init__` already accepted
  `thresholds: DecisionThresholds | None` and passed it through to
  `map_score_to_action()`. No change needed.
- `src/__main__.py` — constructs `DecisionThresholds` from `EngineSettings`,
  logs them at startup ("Decision thresholds: BUY>=0.15 …"), and passes to
  `ScoringLoop(… thresholds=thresholds)`.

## 2. Meme-coin config tuning

Three config files rewritten for volatile DEX tokens:

- `config/weights.yaml` — price-momentum-heavy:
  `w1_sentiment=0.20, w2_velocity=0.10, w3_price_momentum=0.55,
   w4_confluence=0.10, w5_manipulation=0.05`.
  Original defaults: s=0.30 v=0.25 m=0.30 c=0.10 n=0.05.

- `config/risk.yaml` — relaxed gate:
  `min_liquidity_usd=10000` (was 50000),
  `cooldown_minutes=5` (was 15),
  `max_daily_decisions_per_ticker=50` (was 20),
  `max_price_gap_pct=25.0` (was 10.0).

- `.env` — added meme-coin thresholds:
  `DECISION_BUY_THRESHOLD=0.15`, `DECISION_STRONG_BUY_THRESHOLD=0.40`,
  `DECISION_SELL_THRESHOLD=-0.15`, `DECISION_STRONG_SELL_THRESHOLD=-0.40`.

## 3. Restart and verification

- `pkill -f "python3 -m src"` then `cd /home/amal/mt-engine && python3 -m src`
- Health endpoint confirmed all components running on `:8082`
- Verified settings loaded: `buy_threshold: 0.15`, weights from new YAML,
  risk from new YAML

## 4. Live pipeline test — injected data → STRONG_BUY confirmed

Injected fresh market snapshots (price pump simulated) and bullish social
posts for BONK, WIF, POPCAT via Python/Redis. Reset consumer groups so the
engine picked up new data.

Results after one scoring tick:
- **WIF: STRONG_BUY** (score=0.4909, momentum_signal=0.910, Δ5m=+7.6%)
- **POPCAT: STRONG_BUY** (score=0.4869, momentum_signal=0.885, Δ5m=+7.0%)
- Reasons: `["price_breaking_5m_high"]`
- Risk gate: passed all checks on first emission

Subsequent ticks within the 5-minute cooldown correctly suppressed duplicate
signals (action downgraded to HOLD with `checks_failed=["cooldown_active"]`).

The lowered thresholds (BUY≥0.15, STRONG_BUY≥0.40) work correctly: a ~7%
price move alone (no sentiment) crosses STRONG_BUY with w3=0.55.

## 5. Root cause of earlier all-HOLD behavior

- mt-scraper was NOT running — no fresh market or social data flowing
- Social sentiment was 0.0 for all tickers (manually injected posts from
  ~5 hours earlier had expired from the 15-minute rolling window)
- Market snapshots were 58+ minutes old — `price_change_5m` computed to 0
  (no snapshots within the 5-minute window)
- Without sentiment or price change, composite scores maxed at ~0.17,
  well below the original BUY threshold of 0.40

**Fix summary:** Tuned weights toward price momentum (0.55), lowered BUY
threshold to 0.15, relaxed risk gate for micro-cap meme coins. Engine now
produces STRONG_BUY on ≥7% price moves even without social data. For
continuous live operation, mt-scraper must be running to feed
`social:raw` and `market:raw` streams.

---

## 6. Retarget engine to Solana mid-cap alt coins (Opus 4.8, 2026-05-30)

**Goal:** align the engine with the retargeted mt-scraper (Solana-native top-100
by market cap; mid-caps + memecoins) and stop running the meme-coin profile.

### Watchlist
- Synced `config/watchlist.yaml` to mt-scraper's Solana-native top-100 (was a
  mixed BTC/ETH/L1 list). Old list saved as `config/watchlist.memecoins.bak.yaml`.
- All 11 tokens with existing market history (SOL, JTO, BOME, POPCAT, TNSR, MEW,
  WIF, BONK, PYTH, JUP, DRIFT) are in the new list, so backtests still validate
  against the real universe (a subset of it).

### Re-tuned from meme profile → mid-cap profile
| Knob | Meme | Mid-cap | Why |
|---|---|---|---|
| w1_sentiment | 0.20 | 0.30 | mid-caps have real, tradeable social signal |
| w2_velocity | 0.10 | 0.20 | mention spikes matter |
| w3_price_momentum | 0.55 | 0.35 | stop chasing tops; mid-caps trend smoother |
| BUY / STRONG_BUY | 0.15 / 0.40 | 0.25 / 0.50 | fewer, higher-conviction trades |
| min_liquidity | $10k | $100k | screen illiquid pumps |
| cooldown | 5 min | 15 min | less overtrading |
| daily cap/ticker | 50 | 15 | less churn |
| max_price_gap | 25% | 12% | a >12% mid-cap gap = stale/bad print |

### Infrastructure fixes found while building the profit test
1. **Backtest ignored decision thresholds** — `engine.py` hardcoded the default
   0.40/0.70 thresholds instead of the live `.env` thresholds, so backtests did
   NOT reflect live behavior. Wired `DecisionThresholds` through
   `BacktestRunConfig` / CLI (`from_env`) / sweep. (Critical for valid testing.)
2. **Quota counter leaked into live state and across runs** — the risk gate
   hardcoded `engine:quota:{ticker}:{day}` (live namespace), so backtest runs
   (a) polluted the live engine's quota and (b) accumulated across runs until
   every ticker hit its daily cap and all decisions were force-HOLD'd. Routed
   `QUOTA_PREFIX` / `BLOCKED_PREFIX` through the store so the backtest store
   namespaces them under `engine:backtest:*` (cleared on reset).
3. **Crash on `id`-less stream entries** — newer mt-scraper market payloads omit
   `id`; `InboundMarketSnapshot/SocialPost.from_json` now default it.

### Profit testing — honest result
`scripts/tune_midcap.py` sweeps weights × thresholds × risk over the historical
streams and ranks by edge-per-trade with a minimum-trade guard.

- Data available: **42h, 11 tokens** (old meme snapshots; new mid-cap tokens have
  no market history yet). This window was a **downtrend** for those tokens.
- Across all 72 swept configs the **max scoreable trades was 4** (mean 2); 0
  configs reached even 5. **Too thin to optimize or to claim profitability.**
- Clean meme-vs-mid-cap comparison: meme = 33 actionable / 10 scoreable / 60%
  win / **−0.21%**; mid-cap = 14 actionable / 2 scoreable / **−0.09%**. Both
  negative; mid-cap trades less and bleeds less.

**Conclusion / next step:** the mid-cap config is defensible on first principles
and less loss-prone here, but profitability is NOT established. Real validation
requires running the retargeted mt-scraper to accumulate days–weeks of mid-cap
market+social data, then re-running `python3 scripts/tune_midcap.py` (now valid
thanks to the threshold + quota fixes). Do not treat the engine as profitable
until that sweep shows a positive edge over a statistically meaningful trade count.
