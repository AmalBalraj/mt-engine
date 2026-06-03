# mt-engine — Operations Runbook

How to start, stop, monitor, and debug the live decision pipeline.

## The services

```
mt-scraper-dexscreener ─┐
mt-scraper-telegram    ─┼─► Redis (decisions:raw) ◄─ mt-engine ─► friend's executor
                        │   docker container          systemd
                        └── social:raw / market:raw
```

| Service | Manager | What it does | Port |
|---|---|---|---|
| `mt-scraper-redis-1` | docker (mt-scraper compose) | Redis — all streams/state. Password: `Amal@1999` | 6379 |
| `mt-scraper-dexscreener` | systemd | DEX Screener prices → `market:raw` | — |
| `mt-scraper-telegram` | systemd | Telegram posts → `social:raw` | 8081 (scraper health) |
| `mt-engine` | systemd | scores → `decisions:raw` | 8082 (engine health) |

Reddit/Twitter scrapers are not configured (no creds) and are intentionally not run.

---

## One-time install

```bash
# Redis: recreate with the password + restart policy baked in (data persists)
cd /home/amal/mt-scraper && sudo docker compose -f docker-compose.dev.yml up -d redis

# systemd units
sudo cp /home/amal/mt-engine/deploy/mt-engine.service /etc/systemd/system/
sudo cp /home/amal/mt-scraper/deploy/mt-scraper-*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable mt-scraper-dexscreener mt-scraper-telegram mt-engine
```
`enable` makes them auto-start on boot. Add `--now` to also start them immediately.

---

## Start

Order matters only for a cold manual start (everything needs Redis). systemd
auto-restarts services that start before Redis is ready, so order is forgiving.

```bash
# 1. Redis (if not already running)
cd /home/amal/mt-scraper && sudo docker compose -f docker-compose.dev.yml up -d redis

# 2. Scrapers + engine
sudo systemctl start mt-scraper-dexscreener mt-scraper-telegram mt-engine
```

Start a single service:
```bash
sudo systemctl start mt-engine
```

---

## Stop

```bash
# Stop the app services (Redis keeps running)
sudo systemctl stop mt-engine mt-scraper-telegram mt-scraper-dexscreener

# Stop Redis too (full shutdown)
cd /home/amal/mt-scraper && sudo docker compose -f docker-compose.dev.yml stop redis
```

Stop **and** prevent auto-start on boot:
```bash
sudo systemctl disable --now mt-engine mt-scraper-telegram mt-scraper-dexscreener
```

---

## Restart

```bash
sudo systemctl restart mt-engine                       # one service
sudo systemctl restart mt-scraper-dexscreener mt-scraper-telegram mt-engine   # all
```

After editing a `.service` file:
```bash
sudo cp /home/amal/mt-engine/deploy/mt-engine.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl restart mt-engine
```

After editing `.env` (e.g. enabling DeepSeek Tier 3): just `restart` the service.

---

## Monitor — health & status

```bash
# systemd state (active? failed? uptime?)
systemctl status mt-engine mt-scraper-dexscreener mt-scraper-telegram

# one-line summary of all three
systemctl is-active mt-engine mt-scraper-dexscreener mt-scraper-telegram

# health endpoints (JSON, per-component heartbeats)
curl -s localhost:8082/healthz   # engine: social/market consumer, scorer, publisher
curl -s localhost:8081/health    # scraper: reddit/telegram/dexscreener status
```

A healthy engine shows all 4 components `running` with small `last_heartbeat_age_seconds`.

---

## Monitor — logs

```bash
journalctl -u mt-engine -f                  # live tail
journalctl -u mt-engine -n 100 --no-pager   # last 100 lines
journalctl -u mt-engine --since "10 min ago"
journalctl -u mt-scraper-telegram -p err    # errors only

# all three together, live
journalctl -f -u mt-engine -u mt-scraper-dexscreener -u mt-scraper-telegram
```

Look for: `risk gate blocked decision`, `manipulation flag set`, `Published decision`,
`market data stale`, `LLM escalation`.

---

## Monitor — the data itself

`redis-cli` isn't installed on the host; run it inside the container (confirm the
name first with `sudo docker ps --format '{{.Names}}' | grep redis`):

```bash
RC="sudo docker exec mt-scraper-redis-1 redis-cli -a Amal@1999 --no-auth-warning"

$RC PING
$RC XLEN social:raw          # social posts collected
$RC XLEN market:raw          # market snapshots collected
$RC XLEN decisions:raw       # decisions published
$RC XREVRANGE decisions:raw + - COUNT 3      # latest 3 decisions
$RC HGETALL engine:state:JUP                 # live per-ticker state
$RC KEYS 'engine:gate:blocked:*'             # risk-gate block counters
```

Watch BUY/SELL/HOLD as they're published (host, no container needed):
```bash
REDIS_PASSWORD='Amal@1999' EXECUTOR_GROUP=watch START_FROM=new \
  python3 /home/amal/mt-engine/scripts/sample_executor_consumer.py
```

Force a decision through the full pipeline for testing (engine must be running):
```bash
cd /home/amal/mt-engine && python3 scripts/inject_phase5_demo.py
```

---

## Troubleshooting

| Symptom | Check |
|---|---|
| Service won't stay up | `journalctl -u <svc> -n 50` — usually a Redis auth/connection error |
| `NOAUTH`/`WRONGPASS` in logs | `.env` `REDIS_PASSWORD` must equal the Redis password (`Amal@1999`) |
| Engine healthy but only HOLDs | Normal early on — needs a real sentiment+velocity spike; velocity z-score takes ~1–2h to warm up |
| No `social:raw` growth | Telegram scraper — check `journalctl -u mt-scraper-telegram`; session may need re-auth |
| No `market:raw` growth | DEX Screener scraper — check its journal; usually a transient API/network issue (auto-retries) |
| Redis gone after reboot | `sudo docker compose -f /home/amal/mt-scraper/docker-compose.dev.yml up -d redis` |
| Decisions stream stuck at low count | Expected — duplicate HOLDs are suppressed; only state *changes* publish |

---

## Quick reference

```bash
# status
systemctl is-active mt-engine mt-scraper-dexscreener mt-scraper-telegram
# start / stop / restart all
sudo systemctl start   mt-scraper-dexscreener mt-scraper-telegram mt-engine
sudo systemctl stop    mt-engine mt-scraper-telegram mt-scraper-dexscreener
sudo systemctl restart mt-scraper-dexscreener mt-scraper-telegram mt-engine
# logs
journalctl -f -u mt-engine -u mt-scraper-dexscreener -u mt-scraper-telegram
# health
curl -s localhost:8082/healthz; curl -s localhost:8081/health
```
