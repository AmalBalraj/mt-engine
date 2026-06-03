# mt-engine — Dashboard Integration Reference

Accurate as of 2026-05-30 (verified against running code, not ARCHITECTURE.md —
which is an aspirational design doc and is out of date, see "Gotchas").

The engine has **no decisions HTTP API**. A dashboard reads from **Redis directly**
(decisions stream + per-ticker state hashes) and hits **one HTTP endpoint** for health.

---

## 1. Connection details

| What | Value |
|---|---|
| Redis host / port | `localhost:6379` (same box; expose/tunnel if dashboard is remote) |
| Redis password | `Amal@1999` |
| Redis DB | `0` |
| Health HTTP | `http://<server>:8082/healthz` |

All stream entries store a single field **`data`** whose value is a **JSON string**.

---

## 2. Data sources for the dashboard

### A) Decision feed — Redis stream `decisions:raw`  (the event log)
- Capped at 100k entries (`MAXLEN ~`).
- One entry per **published** decision. **Consecutive duplicate HOLDs are suppressed**
  — so this stream is an *event log of changes + every non-HOLD tick*, NOT a
  per-ticker-every-10s sample. Use it for the "recent activity / signal feed" panel.
- History: `XREVRANGE decisions:raw + - COUNT 100`
- Live tail: `XREAD BLOCK 0 STREAMS decisions:raw $`
- Each entry: `{ "data": "<Decision JSON>" }` — schema in §3.

### B) Live per-ticker state — Redis hashes `engine:state:{TICKER}`  (current snapshot)
- One hash per watchlist ticker, rewritten every scorer tick (~10s).
- **This is what you want for a "grid of all 100 tickers" panel** (current score,
  last action, price, liquidity) — because HOLD suppression means the stream won't
  have a fresh row for quiet tickers.
- Read one: `HGETALL engine:state:PYTH`
- Enumerate: `SCAN MATCH engine:state:*` (or read the watchlist, §5, and build keys).

Fields (all stored as strings):

| Field | Meaning |
|---|---|
| `composite_score` | latest score in [-1,1] |
| `last_decision` | last published action (STRONG_BUY/BUY/HOLD/SELL/STRONG_SELL) |
| `last_decision_at` | ISO8601 UTC |
| `latest_price_usd` | last DEX price |
| `price_change_5m` | fractional (0.0539 = +5.39%) — may be absent until 5m of history |
| `liquidity_usd`, `volume_24h`, `buy_sell_ratio` | latest market metrics |
| `market_updated_at` | ISO8601 of last market snapshot (staleness indicator) |
| `sentiment_avg_5m/15m/1h`, `sentiment_momentum_5m` | rolling sentiment |
| `mention_count_5m/15m/1h` | rolling mention counts |
| `velocity_zscore` | mention-rate spike score |
| `source_breakdown_5m` | JSON, e.g. `{"twitter":0,"telegram":0,"reddit":0}` |
| `source_sentiment_5m` | JSON, per-source 5m sentiment mean |

### C) System health — `GET /healthz` (port 8082)
- `200` = all good, `503` = degraded/unhealthy. JSON body:
```json
{ "status": "healthy",
  "components": {
    "social-consumer": {"status":"running","last_heartbeat_age_seconds":7,"details":{"processed":184,"stream":"social:raw"}},
    "market-consumer": {"status":"running","last_heartbeat_age_seconds":6,"details":{"processed":1270,"stream":"market:raw"}},
    "scorer":          {"status":"running","last_heartbeat_age_seconds":9,"details":{"tickers":100}},
    "publisher":       {"status":"running","last_heartbeat_age_seconds":9,"details":{"published_this_tick":1}}
  } }
```
- Components: `social-consumer`, `market-consumer`, `scorer`, `publisher`. Stale > 30s.

### D) (Optional) raw feeds
- `market:raw` — DEX price/vol/liq snapshots (from mt-scraper). `XREVRANGE market:raw + - COUNT N`.
- `social:raw` — social posts. `social:scored` — intermediate scored posts.
- Same `{"data": "<JSON>"}` envelope. Useful for a price chart or raw-mentions panel.

---

## 3. Decision JSON schema (the `data` field in `decisions:raw`)

Verified live sample (PYTH BUY):
```json
{
  "id": "decision:PYTH:1780175962451",
  "ticker": "PYTH",
  "timestamp": "2026-05-30T21:19:22.451918+00:00",
  "action": "BUY",
  "confidence": 0.2773,
  "composite_score": 0.2773,
  "components": {
    "sentiment_signal": 0.0,
    "velocity_signal": 0.0,
    "price_momentum_signal": 0.7923,
    "confluence_bonus": 0.0,
    "manipulation_penalty": 0.0,
    "raw_score_before_clip": 0.2773
  },
  "context": {
    "social_post_count_15m": 0,
    "avg_sentiment_15m": 0.0,
    "sentiment_avg_5m": 0.0,
    "sentiment_avg_1h": 0.0,
    "sentiment_momentum_5m": 0.0,
    "mention_count_5m": 0,
    "mention_count_1h": 0,
    "latest_price_usd": 0.04225,
    "price_change_5m": 0.053879,
    "liquidity_usd": 312181.02,
    "volume_24h": 155664.9,
    "source_breakdown": {"twitter": 0, "telegram": 0, "reddit": 0}
  },
  "reasons": ["price_breaking_5m_high"],
  "risk_gate": {
    "passed": true,
    "checks_run": ["liquidity_floor","manipulation_flag","price_gap","market_freshness","cooldown","daily_quota"],
    "checks_failed": []
  }
}
```

- `action` ∈ `STRONG_BUY | BUY | HOLD | SELL | STRONG_SELL`
- `confidence` = `abs(composite_score)`
- `risk_gate.checks_failed` is empty when passed; for a downgraded decision it lists
  which gate(s) fired, e.g. `["cooldown_active"]`, `["liquidity_below_floor"]`,
  `["price_gap_exceeded","manipulation_flagged"]`, `["daily_quota_exceeded"]`,
  `["market_data_stale"]`. Great for a "why was this blocked" panel.
- `reasons` is a human-readable tag list, e.g. `price_breaking_5m_high`,
  `positive_sentiment_momentum`, `velocity_spike`, `cross_source_bullish`.

---

## 4. Current config (so the dashboard can show thresholds / context)

| Setting | Value |
|---|---|
| BUY / STRONG_BUY threshold | 0.25 / 0.50 |
| SELL / STRONG_SELL threshold | -0.25 / -0.50 |
| weights (s/v/m/c/n) | 0.30 / 0.20 / 0.35 / 0.10 / 0.05 |
| min liquidity | $100,000 |
| cooldown | 15 min |
| daily cap / ticker | 15 |
| max price gap | 12% |
| scorer cadence | ~10s |

(Source of truth: `config/weights.yaml`, `config/risk.yaml`, `.env`. These can change —
read them server-side if you want the dashboard to display live thresholds.)

---

## 5. Watchlist (the 100 tickers)
`config/watchlist.yaml` — Solana-native top-100. `tokens:` is a map keyed by ticker;
each has `name`, `aliases`, `mint_address`, `coingecko_id`, `market_cap_usd`.
Load it server-side to render token names / market caps / Solana mint links.
Note: a ticker only gets market data once the scraper resolves a DEX pair for it, so
expect coverage to ramp — not all 100 will be populated immediately.

---

## 6. Suggested panels
1. **Ticker grid (100)** — from `engine:state:*`: score gauge, last action badge, price,
   5m change, liquidity, staleness (now − `market_updated_at`).
2. **Live signal feed** — tail `decisions:raw`, show non-HOLD with `reasons` + components.
3. **Blocked decisions** — `decisions:raw` where `risk_gate.checks_failed` non-empty.
4. **System health** — poll `/healthz`; red if 503 or any component stale/missing.
5. **Per-ticker drilldown** — `engine:state:{tk}` + `market:raw` history for a price chart.

---

## 7. Gotchas (read this)
- **No `/decisions/{ticker}` HTTP endpoint exists** despite ARCHITECTURE.md §"Decision
  publisher". Only `/healthz`. Use Redis. (Building a read-only FastAPI over Redis is a
  small task if you'd prefer HTTP over direct Redis from the dashboard — ask and it can
  be added to the engine.)
- **HOLD suppression**: `decisions:raw` does not contain a row for every ticker every
  tick. For "current status of everything", read `engine:state:*`, not the stream.
- **Empty social signal early**: right after a scraper (re)start, sentiment/velocity are
  0 and decisions are price-driven only; social fields fill over 15–60 min.
- **Numbers are fractional**: `price_change_5m: 0.0539` = +5.39%.
- **All timestamps are UTC ISO8601.**
- **Stream envelope**: every stream entry is `{"data": "<json string>"}` — parse the
  inner string.
