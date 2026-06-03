# mt-engine — Project Context

Crypto sentiment-driven decision engine. Consumes `social:raw` and `market:raw`
Redis streams from mt-scraper, scores tickers with VADER → FinBERT → LLM
sentiment + price momentum, and emits BUY/SELL/HOLD decisions to `decisions:raw`.

Phases 1-6 complete, Phase 7 (paper executor) and Phase 8 (live executor) pending.

## Quick commands

```bash
# Install
pip install -e ".[dev]"

# Run
python3 -m src

# Tests (128 passing)
python3 -m pytest tests/ -v

# Lint
ruff check src/ tests/

# Health check
curl localhost:8082/healthz | python3 -m json.tool

# Recent decisions
redis-cli -a 'Amal@1999' XREVRANGE decisions:raw + - COUNT 5

# Dashboard
sudo systemctl status mt-dashboard
sudo journalctl -u mt-dashboard -f
curl http://127.0.0.1:8095/api/health | python3 -m json.tool
```

## Dependencies

- **Redis** — shared with mt-scraper (`localhost:6379`, password `Amal@1999`).
  Engine creates consumer group `sentiment-engine` on `social:raw` and `market:raw`.
- **Redis streams** — `social:raw` (mt-scraper social posts), `market:raw`
  (DexScreener/Raydium snapshots), `decisions:raw` (engine output),
  `social:scored` (intermediate scored posts).
- **FinBERT** — loads `ProsusAI/finbert` (~400MB) on first run. Set
  `FINBERT_ENABLED=false` for VADER-only.
- **LLM escalation** — optional Tier 3. Supports Anthropic and DeepSeek.
  Currently configured for DeepSeek v4 Flash (`LLM_PROVIDER=deepseek`).

## Key files

| File | Purpose |
|---|---|
| `config/watchlist.yaml` | ~100 Solana-native top-100 tokens (JUP, JTO, RAY, PYTH, ORCA, BONK, WIF, POPCAT…) |
| `config/weights.yaml` | Scoring weights — currently mid-cap tuned (w3_momentum=0.35) |
| `config/risk.yaml` | Risk gate thresholds — mid-cap floors (liquidity $100k, gap 12%) |
| `config/settings.py` | Pydantic settings, all env-configurable |
| `.env` | Runtime overrides (thresholds, API keys, feature toggles) |
| `src/__main__.py` | Entry point — wires consumers, scorer, gate, publisher, health server |
| `src/scoring/scorer.py` | `CompositeScorer` — tanh-clipped weighted sum |
| `src/scoring/decision_mapper.py` | Score → Action mapping with configurable thresholds |
| `src/scoring/risk_gate.py` | `RiskSanityGate` — liquidity, cooldown, price gap, quota, staleness, signal quality |
| `src/scoring/loop.py` | `ScoringLoop` — per-ticker tick: refresh windows → score → gate → publish |
| `src/consumers/social.py` | Social stream handler — VADER → FinBERT → LLM escalation |
| `src/consumers/market.py` | Market stream handler — writes snapshots to per-ticker sorted set |
| `src/state/store.py` | `TickerStateStore` — Redis-backed rolling-window state |
| `src/backtest/` | Phase 6 backtest framework — replay historical streams |
| `tests/` | 128 tests covering all phases |
| `dashboard/backend/` | Read-only FastAPI API over Redis (port 8090, systemd: `mt-dashboard`) |
| `dashboard/frontend/` | React SPA (Vite + TypeScript + Tailwind), dark trading-terminal UI |
| `dashboard/nginx/dashboard.conf` | nginx server block on port 8095, proxies /api + /ws to backend |
| `dashboard/deploy/dashboard.service` | systemd unit for the dashboard backend |

## Architecture

```
mt-scraper Redis
  ├── social:raw ──→ SocialConsumer ──→ state:sentiment zsets
  ├── market:raw ──→ MarketConsumer ──→ state:market zsets
  │                                         │
  │                                    ScoringLoop (every 10s)
  │                                    refresh → score → gate → publish
  │                                         │
  └── decisions:raw ←──────────────────────┘
```

Scoring formula: `score = w1*tanh(sentiment*2) + w2*tanh(velocity/3) + w3*tanh(priceΔ*20) + w4*confluence - w5*manipulation`

## Dashboard

Real-time monitoring dashboard at **http://140.245.194.175:8095** (IP-only, no TLS).

- **Backend**: FastAPI on port 8090, reads Redis read-only, exposes REST API + WebSocket
- **Frontend**: React SPA with dark terminal theme, 7 panels (Decisions, Ticker Grid, Detail, Blocked, Trending, Social Feed, Config)
- **nginx**: Serves frontend + proxies `/api` and `/ws` to backend on dedicated port 8095
- **systemd**: `mt-dashboard.service` manages the backend (auto-restarts on failure)

API endpoints: `/api/decisions`, `/api/tickers`, `/api/tickers/{ticker}`, `/api/tickers/{ticker}/history`,
`/api/feed`, `/api/trending`, `/api/health`, `/api/config`, `/api/config/watchlist`, WebSocket at `/ws`.

Public access requires port 8095 open in **both** OS firewall (`sudo ufw status`, port 8095) and
Oracle Cloud VCN security list. Dashboard never writes to Redis — all reads are consumergroup-free
(`XREVRANGE`, `HGETALL`, `SCAN`). Full docs: `dashboard/README.md`.

## Current config (mid-cap tuned)

Pulls weight off raw price-chasing toward sentiment/velocity vs. the prior meme profile;
raises risk floors back up (the meme profile's hair-trigger overtrading bled money in backtest).

| Setting | Value | Default | Prior (meme) |
|---|---|---|---|
| BUY threshold | 0.25 | 0.40 | 0.15 |
| STRONG_BUY threshold | 0.50 | 0.70 | 0.40 |
| SELL / STRONG_SELL threshold | -0.25 / -0.50 | -0.40 / -0.70 | — |
| weights (s/v/m/c/n) | 0.30 / 0.20 / 0.35 / 0.10 / 0.05 | 0.30 / 0.25 / 0.30 / 0.10 / 0.05 | 0.20 / 0.10 / 0.55 / 0.10 / 0.05 |
| Min liquidity | $100,000 | $50,000 | $10,000 |
| Cooldown | 15 min | 15 min | 5 min |
| Daily cap | 15/ticker | 20 | 50/ticker |
| Max price gap | 12% | 10% | 25% |
| Max market staleness | 300s | — | — |
| Signal quality min signals | 2 | 2 | — (new) |
| Signal quality active threshold | 0.2 | 0.2 | — (new) |

## Conventions

- Python 3.10+, async/await throughout
- Redis keys: `engine:state:{ticker}` (hash), `engine:market:{ticker}` (zset),
  `engine:sentiment:{ticker}:{source}` (zset), `engine:mentions:{ticker}` (zset)
- Stream entries use single `data` field (JSON bytes)
- Consumer group name: `sentiment-engine`
- HOLD duplicate suppression: consecutive HOLDs not republished
- Rollback: `revert_turn` tool restores workspace files from git snapshots

## Data archive (durable history)

Redis streams are capped at `MAXLEN ~100_000`; at current rates `market:raw` (the DEX
price history needed to score decisions) holds only **~12 days** before trimming. To
keep history for later analysis:

- `scripts/archive_streams.py` — incrementally appends *new* stream entries to
  day-partitioned, append-only JSONL under `data_archive/<stream>/<YYYY-MM-DD>.jsonl`
  (gitignored). Idempotent via `data_archive/.cursors.json`. Each line:
  `{"id", "ts_ms", "fields"}` with the `data` field pre-parsed to an object.
- Archives `market:raw`, `decisions:raw`, `social:raw`, `social:scored`.
- Runs every 6h via **Hermes cron** job `mt-engine-stream-archive` (`--no-agent`,
  wrapper `~/.hermes/scripts/archive_streams.sh`, delivers to Telegram). Silent on
  healthy runs; alerts on errors or a stalled pipeline (0 new market snapshots).
  Manage: `python -m hermes_cli.main cron list|pause|run`. Paper trail:
  `/tmp/mt_engine_archive.log`.
- To score decisions later, load `data_archive/` instead of Redis (Redis only retains
  ~12 days). Manual run: `python3 scripts/archive_streams.py` (`ARCHIVE_VERBOSE=1` to
  print a summary).

## Active work

- Engine running live on port 8082
- Mid-cap tuned: price-driven BUY around ~5%+ moves; sentiment/velocity fill in as scraper data accrues
- NEEDS mt-scraper running for continuous live data flow
- Dashboard built and deployed at `http://140.245.194.175:8095` (see `dashboard/README.md`)
- Next: start mt-scraper, then Phase 7 paper executor

