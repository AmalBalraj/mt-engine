# Build a real-time monitoring dashboard for "mt-engine" (a crypto sentiment decision engine)

> Data contracts, config values, and schemas below are **verified against the running code**
> (as of 2026-05-30), not aspirational. Build to these exactly.

## Context

I run a crypto trading pipeline on a single Oracle Linux server:

- **mt-scraper** ingests social posts (Reddit/Telegram/Twitter) and DEX market data
  (DexScreener, Solana-only) into Redis streams.
- **mt-engine** consumes those streams, scores each ticker (VADER → FinBERT → optional LLM
  sentiment + price momentum), and emits **STRONG_BUY / BUY / HOLD / SELL / STRONG_SELL**
  decisions per ticker into a Redis stream `decisions:raw`, and rewrites a per-ticker state
  hash every ~10s.

I want a **read-only web dashboard** to monitor this engine live. The engine does NOT place
trades — this is purely observability over its decisions, sentiment, market data, and health.

## CRITICAL architectural constraint

The engine exposes **only** `GET /healthz` on port 8082 (component heartbeats). **There is
no HTTP API for the actual data** (no `/decisions/{ticker}` — ignore any doc that says
otherwise). All data lives in **Redis**. So you must build the dashboard in two parts:

1. **A thin read-only backend API** (FastAPI, Python) that connects to Redis and exposes
   clean JSON endpoints (`/api/decisions`, `/api/tickers`, `/api/feed`, `/api/health`, etc.).
   - Open Redis with `decode_responses=True` (the engine/scraper write `bytes`).
   - **Create your OWN consumer group** named `dashboard` if you tail streams with groups —
     do NOT use `sentiment-engine` or `archiver` (those belong to the engine/archiver and
     you'd steal their messages). For most reads just use `XREVRANGE` (no group needed).
   - Add a WebSocket or SSE endpoint that pushes new decisions as they land for live updates.
2. **A frontend SPA** that consumes that backend (never touches Redis directly).

## Redis connection
| What | Value |
|---|---|
| Host / port | `localhost:6379` (same box; tunnel/expose if dashboard is remote) |
| Password | `Amal@1999` |
| DB | `0` |
| Health HTTP | `http://localhost:8082/healthz` |

Every stream entry stores a single field **`data`** whose value is a **JSON string** — parse the inner string.

## Data sources (all in Redis)

### A) Decision feed — stream `decisions:raw` (the event log)
- Capped at 100k entries (`MAXLEN ~`). One entry per **published** decision.
- **Consecutive duplicate HOLDs are suppressed** — so this stream is an *event log of changes
  + every non-HOLD tick*, NOT a per-ticker-every-10s sample. Use it for the
  "recent activity / signal feed" panel.
- History: `XREVRANGE decisions:raw + - COUNT 100`. Live tail: `XREAD BLOCK 0 STREAMS decisions:raw $`.

### B) Live per-ticker state — hashes `engine:state:{TICKER}` (current snapshot)
- One hash per watchlist ticker, rewritten every scorer tick (~10s).
- **This is what you want for a "grid of all 100 tickers" panel** — because HOLD suppression
  means the decision stream won't have a fresh row for quiet tickers.
- Read one: `HGETALL engine:state:PYTH`. Enumerate: `SCAN MATCH engine:state:*` (or build keys
  from the watchlist, §E). Fields (all stored as strings):

| Field | Meaning |
|---|---|
| `composite_score` | latest score in [-1,1] |
| `last_decision` | last published action |
| `last_decision_at` | ISO8601 UTC |
| `latest_price_usd` | last DEX price |
| `price_change_5m` / `price_change_1h` / `price_change_24h` | fractional (`0.0539` = +5.39%); may be absent until enough history |
| `liquidity_usd`, `volume_24h`, `buy_sell_ratio` | latest market metrics |
| `market_updated_at` | ISO8601 of last market snapshot (staleness indicator) |
| `sentiment_avg_5m` / `15m` / `1h`, `sentiment_momentum_5m` | rolling sentiment |
| `mention_count_5m` / `15m` / `1h` | rolling mention counts |
| `velocity_zscore` | mention-rate spike score |
| `source_breakdown_5m` | JSON string, e.g. `{"twitter":0,"telegram":0,"reddit":0}` |
| `source_sentiment_5m` | JSON string, per-source 5m sentiment mean |

### C) System health — `GET /healthz` (port 8082)
`200` = all good, `503` = degraded/unhealthy. Body:
```json
{ "status": "healthy",
  "components": {
    "social-consumer": {"status":"running","last_heartbeat_age_seconds":7,"details":{"processed":184,"stream":"social:raw"}},
    "market-consumer": {"status":"running","last_heartbeat_age_seconds":6,"details":{"processed":1270,"stream":"market:raw"}},
    "scorer":          {"status":"running","last_heartbeat_age_seconds":9,"details":{"tickers":100}},
    "publisher":       {"status":"running","last_heartbeat_age_seconds":9,"details":{"published_this_tick":1}}
  } }
```
Components: `social-consumer`, `market-consumer`, `scorer`, `publisher`. Stale > 30s.
(Raw heartbeat keys also exist: `engine:heartbeat:{component}`, string JSON, TTL ~30s.)

### D) (Optional) raw feeds — from mt-scraper, same `{"data":"<JSON>"}` envelope
- `market:raw` — DEX price/vol/liquidity snapshots; market data is in `raw_metadata`:
  `price_usd, volume_24h, liquidity_usd, market_cap, fdv, buys_24h, sells_24h, buy_sell_ratio, dex_id`.
  Useful for a per-ticker price chart history.
- `social:raw` — raw social posts. `social:scored` — intermediate per-post sentiment
  (post_id, tickers, sentiment -1..1, confidence, model_used). Useful for a raw-mentions panel.
- `velocity:snapshot:{ticker}` (string JSON, from scraper):
  `{ticker, mention_count, mentions_per_minute, rolling_avg, zscore, sources{}, window_counts{5m,15m,1h,4h,24h}}`.
  A spike = `zscore > 2.0`.

### E) Watchlist — `config/watchlist.yaml` (~100 Solana-native top-100 tokens)
`tokens:` is a map keyed by ticker; each has `name`, `aliases`, `mint_address`,
`coingecko_id`, `market_cap_usd`. Load it server-side to render token names, market caps,
and Solana mint links. A ticker only gets market data once the scraper resolves a DEX pair,
so expect coverage to ramp — not all 100 are populated immediately.

## Decision JSON schema (the `data` field in `decisions:raw`) — verified live sample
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
- `action` ∈ `STRONG_BUY | BUY | HOLD | SELL | STRONG_SELL`. `confidence` = `abs(composite_score)`.
- `risk_gate.checks_failed` is empty when passed; for a **downgraded** decision it lists which
  gate(s) fired, e.g. `["cooldown_active"]`, `["liquidity_below_floor"]`,
  `["price_gap_exceeded","manipulation_flagged"]`, `["daily_quota_exceeded"]`,
  `["market_data_stale"]`. Great for a "why was this blocked" panel.
- `reasons` is a human-readable tag list: `price_breaking_5m_high`, `price_breaking_5m_low`,
  `positive_sentiment_momentum`, `velocity_spike`, `cross_source_bullish`.

## Current engine config (verified — show these as live context on the dashboard)
| Setting | Value |
|---|---|
| BUY / STRONG_BUY threshold | 0.25 / 0.50 |
| SELL / STRONG_SELL threshold | -0.25 / -0.50 |
| weights (sentiment/velocity/momentum/confluence/manipulation) | 0.30 / 0.20 / 0.35 / 0.10 / 0.05 |
| min liquidity | $100,000 |
| cooldown | 15 min |
| daily cap / ticker | 15 |
| max price gap | 12% |
| max market staleness | 300s |
| scorer cadence | ~10s |

Source of truth: `config/weights.yaml`, `config/risk.yaml`, `.env`. These can change — read
them server-side if you want the dashboard to display live thresholds (this is a "mid-cap"
profile; a prior "meme-coin" profile used different values).

## Dashboard panels (what I want to see)

1. **Decision stream (live)** — newest decisions first, color-coded by action
   (STRONG_BUY/BUY green shades, HOLD gray, SELL/STRONG_SELL red). Show ticker, action,
   confidence, score, `reasons`, components, and timestamp. Auto-update via WebSocket/SSE.
2. **Ticker grid (all ~100)** — from `engine:state:*`: score gauge, last-action badge,
   sentiment (15m), velocity z-score (highlight > 2.0), price, `price_change_5m`, liquidity,
   volume, staleness (now − `market_updated_at`). Sortable; filter by action/score.
3. **Ticker detail view** — click a ticker: price chart (from `market:raw` history),
   score-over-time, component breakdown (sentiment/velocity/momentum/confluence/manipulation)
   as bar or radar, recent decisions for that ticker, recent scored posts, source breakdown.
4. **Blocked decisions** — `decisions:raw` where `risk_gate.checks_failed` is non-empty;
   show which gate fired (the "why blocked" panel).
5. **Trending / spikes** — tickers sorted by velocity zscore & mentions_per_minute.
6. **Live social feed** — recent scored posts with sentiment badges and source icons.
7. **System health** — poll `/healthz`; engine + scraper components, green/red, last-seen age;
   overall up/degraded banner (red on 503 or any stale/missing component).

For time-series charts, the backend should keep its own lightweight rolling history (snapshot
into memory or a small SQLite/Redis series), since the streams are capped (~100k) and HOLD
suppression means `decisions:raw` is not a clean per-ticker time series.

## Tech & quality bar
- Frontend: React + Vite + TypeScript, Tailwind, a charting lib (Recharts or similar).
  Dark theme, dense "trading terminal" aesthetic, responsive.
- Backend: FastAPI + redis-py (async), Pydantic models matching the schemas above, CORS
  enabled, WebSocket/SSE for live decisions, graceful handling of missing/stale keys.
- Clean separation, typed, documented. Include a README with run instructions.

## Deployment (no domain — IP only)
- Server public IP: `140.245.194.175`. Accessed by IP, no domain/TLS needed.
- nginx is already installed and an existing site `gentree` owns ports 80 (default_server)
  and 443, plus proxies `/api/` to localhost:3000. **Do not disturb that.** So:
  - Run the dashboard backend on a new port (e.g. `8090`) and serve the built frontend +
    proxy its API on a **separate nginx server block listening on a dedicated port**
    (e.g. `listen 8095;`) so it's reachable at `http://140.245.194.175:8095`.
  - Provide the nginx server-block config and a `systemd` unit for the backend (mirror the
    style of `/home/amal/mt-engine/deploy/mt-engine.service`: `Type=simple`, `User=amal`,
    `Restart=on-failure`).
- Document the exact commands to build the frontend, install/run the backend, open the
  firewall port (note: Oracle Cloud needs both the OS firewall AND the VCN security list),
  and reload nginx.

## Gotchas (read this)
- **No data HTTP API** — only `/healthz`. Everything else is Redis.
- **HOLD suppression** — `decisions:raw` has no row for every ticker every tick. For
  "current status of everything", read `engine:state:*`, not the stream.
- **Empty social signal early** — right after a scraper (re)start, sentiment/velocity are 0
  and decisions are price-driven only; social fields fill over 15–60 min.
- **Numbers are fractional** — `price_change_5m: 0.0539` = +5.39%.
- **All timestamps are UTC ISO8601** (heartbeat/velocity timestamps are unix floats).
- **Stream envelope** — every stream entry is `{"data": "<json string>"}`; parse the inner string.

## Deliverables
1. Backend service (code + requirements + systemd unit).
2. Frontend SPA (code + build output).
3. nginx server-block config for the new port.
4. README: architecture, all API endpoints, env vars, and step-by-step deploy on this server.

Start by proposing the project structure and the backend API endpoint list, then implement.
