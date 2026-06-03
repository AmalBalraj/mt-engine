#!/usr/bin/env python3
"""Incrementally archive Redis streams to durable JSONL on disk.

The engine and mt-scraper publish to Redis streams capped at MAXLEN ~100k. At
current rates `market:raw` (the DEX price history) holds only ~12 days before the
oldest entries are trimmed — so a decision emitted today can't be scored against
forward prices a couple of weeks later. This script appends *only new* entries to
append-only, day-partitioned JSONL files so the full history survives the trim and
stays queryable weeks/months on.

Idempotent: a per-stream cursor (last archived entry id) is persisted, and ranges
are read exclusively after it, so re-runs never duplicate or skip entries.

Layout:
    <ARCHIVE_DIR>/<stream_with_underscores>/<YYYY-MM-DD>.jsonl   # UTC day of entry
    <ARCHIVE_DIR>/.cursors.json                                  # {stream: last_id}

Each JSONL line: {"id": "<redis-id>", "ts_ms": <int>, "fields": {...}}
The single `data` field (JSON bytes in Redis) is parsed back into an object, so the
archive is directly loadable without a second decode step.

Env overrides: REDIS_HOST, REDIS_PORT, REDIS_PASSWORD, REDIS_DB, ARCHIVE_DIR,
ARCHIVE_STREAMS (comma-separated), ARCHIVE_VERBOSE=1 (report even on healthy runs).

Exit code is always 0 so the scheduler stays happy; problems are surfaced on stdout
(delivered by Hermes) and a stalled pipeline (0 new market snapshots) is flagged.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

import redis

REDIS_HOST = os.environ.get("REDIS_HOST", "localhost")
REDIS_PORT = int(os.environ.get("REDIS_PORT", "6379"))
REDIS_PASSWORD = os.environ.get("REDIS_PASSWORD", "Amal@1999")
REDIS_DB = int(os.environ.get("REDIS_DB", "0"))
ARCHIVE_DIR = os.environ.get("ARCHIVE_DIR", "/home/amal/mt-engine/data_archive")
STREAMS = [
    s.strip()
    for s in os.environ.get(
        "ARCHIVE_STREAMS", "market:raw,decisions:raw,social:raw,social:scored"
    ).split(",")
    if s.strip()
]
VERBOSE = os.environ.get("ARCHIVE_VERBOSE", "") not in ("", "0", "false", "False")
CURSOR_FILE = os.path.join(ARCHIVE_DIR, ".cursors.json")
BATCH = 5000


def load_cursors() -> dict:
    try:
        with open(CURSOR_FILE) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_cursors(cursors: dict) -> None:
    tmp = CURSOR_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cursors, f, indent=2)
    os.replace(tmp, CURSOR_FILE)  # atomic


def decode_fields(fields: dict) -> dict:
    out = {}
    for k, v in fields.items():
        key = k.decode() if isinstance(k, bytes) else k
        val = v.decode() if isinstance(v, bytes) else v
        if key == "data" and isinstance(val, str):
            try:
                val = json.loads(val)
            except (ValueError, TypeError):
                pass
        out[key] = val
    return out


def iter_new(r: redis.Redis, stream: str, last_id: str | None):
    """Yield (id, fields) for every entry strictly after last_id, paginated."""
    start = f"({last_id}" if last_id else "-"
    while True:
        entries = r.xrange(stream, min=start, max="+", count=BATCH)
        if not entries:
            return
        for entry in entries:
            yield entry
        start = "(" + entries[-1][0].decode()
        if len(entries) < BATCH:
            return


def archive_stream(r: redis.Redis, stream: str, last_id: str | None):
    """Append new entries to day-partitioned JSONL. Returns (count, new_last_id)."""
    sdir = os.path.join(ARCHIVE_DIR, stream.replace(":", "_"))
    os.makedirs(sdir, exist_ok=True)
    count = 0
    new_last = last_id
    open_files: dict[str, "object"] = {}
    try:
        for eid, fields in iter_new(r, stream, last_id):
            eid_s = eid.decode()
            ts_ms = int(eid_s.split("-")[0])
            day = datetime.fromtimestamp(ts_ms / 1000, timezone.utc).strftime("%Y-%m-%d")
            rec = {"id": eid_s, "ts_ms": ts_ms, "fields": decode_fields(fields)}
            fh = open_files.get(day)
            if fh is None:
                fh = open(os.path.join(sdir, f"{day}.jsonl"), "a")
                open_files[day] = fh
            fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
            count += 1
            new_last = eid_s
    finally:
        for fh in open_files.values():
            fh.close()
    return count, new_last


def dir_size_mb(path: str) -> float:
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total / (1024 * 1024)


def main() -> int:
    os.makedirs(ARCHIVE_DIR, exist_ok=True)
    try:
        r = redis.Redis(
            host=REDIS_HOST, port=REDIS_PORT, password=REDIS_PASSWORD, db=REDIS_DB
        )
        r.ping()
    except Exception as e:  # noqa: BLE001 - report any connection failure
        print(f"⚠️ mt-engine archive FAILED — cannot reach Redis: {e}")
        return 0

    cursors = load_cursors()
    results = {}
    errors = []
    for stream in STREAMS:
        try:
            count, new_last = archive_stream(r, stream, cursors.get(stream))
            results[stream] = count
            if new_last:
                cursors[stream] = new_last
        except Exception as e:  # noqa: BLE001 - keep archiving other streams
            errors.append(f"{stream}: {e}")
            results[stream] = -1
    save_cursors(cursors)

    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    size = dir_size_mb(ARCHIVE_DIR)
    lines = [f"\U0001f4e6 mt-engine stream archive — {now}"]
    for stream in STREAMS:
        n = results.get(stream, 0)
        lines.append(f"  {stream:<14} {'ERR' if n < 0 else f'+{n}'}")
    lines.append(f"  on-disk: {size:.1f} MB at {ARCHIVE_DIR}")
    report = "\n".join(lines)

    # Healthy = no errors AND market:raw advanced (pipeline alive). Stay silent on
    # healthy runs unless ARCHIVE_VERBOSE; shout on errors or a stalled pipeline.
    market_stalled = results.get("market:raw", 0) == 0
    healthy = not errors and not market_stalled

    if errors:
        print("⚠️ mt-engine archive had errors:")
        for err in errors:
            print(f"  {err}")
        print(report)
    elif market_stalled:
        print("⚠️ mt-engine archive: market:raw produced 0 new snapshots "
              "since last run — scraper may be down.")
        print(report)
    elif VERBOSE:
        print(report)
    # else: healthy + quiet -> empty stdout -> Hermes stays silent

    return 0


if __name__ == "__main__":
    sys.exit(main())
