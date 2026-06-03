# mt-engine Dashboard

Real-time monitoring dashboard for the **mt-engine** crypto sentiment decision engine.

Dark-themed trading-terminal SPA with live WebSocket updates. Read-only — observes Redis streams and hashes from mt-engine and mt-scraper; never writes to engine data keys.

## Architecture

```
┌─────────────┐     ┌──────────────────┐     ┌───────────────────┐
│  Browser     │────▶│  nginx (:8095)   │────▶│  Backend (:8090)  │
│  React SPA   │     │  static files +  │     │  FastAPI + redis  │
│  WebSocket   │     │  /api + /ws proxy│     │                   │
└─────────────┘     └──────────────────┘     └────────┬──────────┘
                                                      │
                                              ┌───────┴───────┐
                                              │    Redis      │
                                              │ localhost:6379 │
                                              │ (mt-scraper   │
                                              │  + mt-engine)  │
                                              └───────────────┘
```

### Components

| Component | Port | Role |
|-----------|------|------|
| **Backend** (FastAPI) | 8090 | Reads Redis, serves JSON REST API + WebSocket |
| **Frontend** (React SPA) | built to `dist/` | Dark terminal UI, served by nginx |
| **nginx** | 8095 | Serves static frontend, proxies `/api` and `/ws` to backend |

The existing `gentree` nginx server on ports 80/443 is untouched — dashboard lives on a dedicated port.

## Project structure

```
dashboard/
├── backend/
│   ├── main.py              # FastAPI app, lifespan, CORS, route registration
│   ├── redis_client.py      # Async Redis pool (decode_responses=True)
│   ├── config_reader.py     # Reads engine YAML configs (watchlist, weights, risk)
│   ├── schemas.py           # Pydantic models matching engine data contracts
│   ├── requirements.txt     # Python dependencies
│   └── routes/
│       ├── decisions.py     # /api/decisions — recent decisions from decisions:raw
│       ├── tickers.py       # /api/tickers — per-ticker state from engine:state:*
│       ├── health.py        # /api/health — engine /healthz proxy + Redis heartbeats
│       ├── feed.py          # /api/feed — scored social posts from social:scored
│       ├── trending.py      # /api/trending — velocity zscores from velocity:snapshot:*
│       ├── config.py        # /api/config — current engine thresholds/weights/risk
│       └── ws.py            # /ws — WebSocket for live decision streaming
├── frontend/
│   ├── package.json         # Vite + React + TypeScript + Tailwind + Recharts
│   ├── vite.config.ts       # Dev proxy to backend
│   ├── tsconfig.json
│   ├── tailwind.config.js   # Dark terminal theme colors
│   ├── postcss.config.js
│   ├── index.html
│   ├── public/vite.svg
│   └── src/
│       ├── main.tsx
│       ├── App.tsx          # Tab-based layout with health bar header
│       ├── index.css        # Tailwind + scrollbar + Recharts dark overrides
│       ├── lib/
│       │   ├── types.ts     # TypeScript interfaces matching API responses
│       │   └── api.ts       # Fetch wrappers for all endpoints
│       ├── hooks/
│       │   └── useWebSocket.ts  # WebSocket hook with auto-reconnect
│       └── components/
│           ├── ui.tsx           # Shared: ActionBadge, ScoreBar, SentimentBadge, formatters
│           ├── HealthBar.tsx    # Top-bar health summary
│           ├── DecisionStream.tsx  # Panel 1: live decision feed
│           ├── TickerGrid.tsx      # Panel 2: all ~100 tickers with filters
│           ├── TickerDetail.tsx    # Panel 3: ticker detail modal (charts, history)
│           ├── BlockedDecisions.tsx # Panel 4: risk gate failures
│           ├── TrendingPanel.tsx    # Panel 5: velocity spikes
│           ├── SocialFeed.tsx       # Panel 6: scored social posts
│           └── ConfigPanel.tsx      # Panel 7: engine thresholds display
├── nginx/
│   └── dashboard.conf       # nginx server block for port 8095
├── deploy/
│   └── dashboard.service    # systemd unit for the backend
└── README.md
```

## API endpoints

All endpoints are read-only GET. The backend creates its own Redis connection; no engine consumer groups are used.

| Endpoint | Description |
|---|---|
| `GET /api/decisions?count=100` | Recent decisions from `decisions:raw` stream (newest first) |
| `GET /api/decisions/blocked?count=50` | Decisions where `risk_gate.checks_failed` is non-empty |
| `GET /api/decisions/{ticker}?count=50` | Recent decisions for a specific ticker |
| `GET /api/tickers` | All ticker states from `engine:state:*` hashes (enriched with watchlist) |
| `GET /api/tickers/{ticker}` | Single ticker state detail |
| `GET /api/tickers/{ticker}/history?count=200` | Market price snapshots for charting (from `market:raw`) |
| `GET /api/feed?count=50&source=twitter` | Recent scored social posts (filterable by source) |
| `GET /api/trending?min_zscore=0&limit=20` | Tickers ranked by velocity zscore |
| `GET /api/health` | Aggregated health: engine `/healthz` + Redis heartbeats |
| `GET /api/config` | Current engine configuration (weights, thresholds, risk gates) |
| `GET /api/config/watchlist` | Full watchlist with token metadata |
| `WS /ws` | WebSocket — pushes new decisions as JSON as they land in `decisions:raw` |

### Health status logic
- **healthy** — all components report `running` with heartbeat age ≤ 30s
- **degraded** — one or more components are `stale` (>30s since last heartbeat)
- **unhealthy** — one or more components are down/missing, or engine unreachable

## Dashboard panels

1. **Decisions** — live feed of recent decisions, color-coded by action. Auto-updates via WebSocket.
2. **Ticker Grid** — all ~100 watchlist tickers with score, action, price, Δ5m, sentiment, velocity zscore, liquidity, staleness. Searchable, filterable by action, sortable.
3. **Ticker Detail** (click any ticker) — price chart (Recharts), component breakdown bar, current state summary, recent decisions.
4. **Blocked** — decisions where risk gates fired; shows which checks failed (liquidity, cooldown, price gap, etc.)
5. **Trending** — velocity zscores ranked highest-first; highlights spikes (z > 2.0 = ⚡).
6. **Social Feed** — recent scored posts with sentiment badges, source icons, ticker tags.
7. **Config** — current engine thresholds, scoring weights with bars, risk gate parameters, feature toggles.

## Deploy on this server

### Prerequisites
- Node.js ≥ 18 (for frontend build)
- Python ≥ 3.10 with `pip`
- nginx already installed and running
- Redis running (via mt-scraper Docker compose or standalone)

### 1. Install backend dependencies

```bash
cd /home/amal/mt-engine
pip install -r dashboard/backend/requirements.txt
# Ensure uvicorn is in PATH: pip install uvicorn[standard]
```

### 2. Build the frontend

```bash
cd /home/amal/mt-engine/dashboard/frontend
npm install
npm run build
# Output in dist/
```

### 3. Install and start the systemd service

```bash
sudo cp /home/amal/mt-engine/dashboard/deploy/dashboard.service /etc/systemd/system/mt-dashboard.service
sudo systemctl daemon-reload
sudo systemctl enable mt-dashboard
sudo systemctl start mt-dashboard
```

Check logs:
```bash
sudo journalctl -u mt-dashboard -f
```

### 4. Configure nginx

```bash
sudo cp /home/amal/mt-engine/dashboard/nginx/dashboard.conf /etc/nginx/sites-available/dashboard
sudo ln -s /etc/nginx/sites-available/dashboard /etc/nginx/sites-enabled/dashboard
sudo nginx -t         # test config
sudo nginx -s reload  # reload
```

### 5. Open firewall port 8095

Oracle Cloud requires **both** the OS firewall AND the VCN security list:

```bash
# OS firewall
sudo firewall-cmd --permanent --add-port=8095/tcp
sudo firewall-cmd --reload
```

In the Oracle Cloud Console:
- Go to **Networking → Virtual Cloud Networks → (your VCN) → Security Lists**
- Add an ingress rule: Source `0.0.0.0/0`, IP Protocol `TCP`, Destination Port Range `8095`

### 6. Verify

```bash
# Backend health
curl http://localhost:8090/

# Backend API
curl http://localhost:8090/api/tickers | python3 -m json.tool | head -20

# Through nginx
curl http://140.245.194.175:8095/api/tickers | python3 -m json.tool | head -20
```

Open `http://140.245.194.175:8095` in a browser.

## Environment variables

The backend reads these from the mt-engine `.env` file (via the systemd `EnvironmentFile` directive):

| Variable | Default | Purpose |
|---|---|---|
| `REDIS_HOST` | `localhost` | Redis host |
| `REDIS_PORT` | `6379` | Redis port |
| `REDIS_PASSWORD` | `Amal@1999` | Redis password |
| `REDIS_DB` | `0` | Redis database |

Engine config is read directly from YAML files in the mt-engine root (`config/watchlist.yaml`, `config/weights.yaml`, `config/risk.yaml`).

## Development

```bash
# Terminal 1: Start backend
cd /home/amal/mt-engine
uvicorn dashboard.backend.main:app --host 0.0.0.0 --port 8090 --reload

# Terminal 2: Start frontend (dev server with proxy)
cd /home/amal/mt-engine/dashboard/frontend
npm install
npm run dev
# Opens at http://localhost:5173 — Vite proxies /api and /ws to :8090
```

## Key design decisions

- **No engine consumer groups** — the dashboard never reads from `social:raw` or `market:raw` using consumer groups. All reads are direct (`XREVRANGE`, `HGETALL`, `SCAN`, `GET`, `XREAD` for WebSocket). The `dashboard` consumer group name is reserved but unused for now.
- **HOLD suppression aware** — Ticker Grid reads from `engine:state:*` hashes (not `decisions:raw`) because HOLDs are suppressed in the stream. The Decision Stream panel uses the stream for event-log display.
- **Server-side config reads** — weights, thresholds, and risk parameters are read from YAML and environment at request time, so the dashboard reflects live config changes without restart.
- **Stream envelope parsing** — all Redis stream entries use the `{"data": "<json string>"}` envelope; the backend parses the inner JSON string.
- **Watchlist enrichment** — ticker names, market caps, and mint addresses are merged from `config/watchlist.yaml` at read time.
