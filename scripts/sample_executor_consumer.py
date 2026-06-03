"""Reference consumer for the `decisions:raw` stream — hand this to whoever
builds the execution engine.

It is the *only* contract between mt-engine and a downstream executor:

  • Stream key : decisions:raw   (Redis Streams, capped ~100k entries)
  • Entry shape: one field `data` whose value is a JSON string (the Decision
                 document — see ARCHITECTURE.md "Output — published to
                 decisions:raw" for every field).
  • Delivery   : use your OWN consumer group (NOT "sentiment-engine", which is
                 mt-engine's input group). A separate group gives you an
                 independent cursor + at-least-once delivery, so a restart
                 resumes where you left off and mt-engine is unaffected.

The executor is responsible for idempotency (decisions can be redelivered) and
for ACKing only after it has durably handled a decision.

Run:
    REDIS_HOST=localhost REDIS_PORT=6379 python3 scripts/sample_executor_consumer.py

Env:
    REDIS_HOST, REDIS_PORT, REDIS_PASSWORD, REDIS_DB   — connection
    EXECUTOR_GROUP   (default "executor")              — your consumer group
    EXECUTOR_NAME    (default "executor-1")            — this worker's id
    START_FROM       ("new" = only future decisions [default], "all" = backlog)
"""

from __future__ import annotations

import asyncio
import json
import os

import redis.asyncio as redis

STREAM = "decisions:raw"
GROUP = os.getenv("EXECUTOR_GROUP", "executor")
CONSUMER = os.getenv("EXECUTOR_NAME", "executor-1")
ACTIONABLE = {"BUY", "STRONG_BUY", "SELL", "STRONG_SELL"}


async def ensure_group(r: redis.Redis) -> None:
    # MKSTREAM creates the stream if mt-engine hasn't published yet.
    # "$" = deliver only decisions added after the group is created;
    # "0" = replay the whole retained backlog first.
    start_id = "$" if os.getenv("START_FROM", "new") == "new" else "0"
    try:
        await r.xgroup_create(STREAM, GROUP, id=start_id, mkstream=True)
        print(f"created consumer group {GROUP!r} on {STREAM} (start={start_id})")
    except redis.ResponseError as e:
        if "BUSYGROUP" in str(e):
            print(f"consumer group {GROUP!r} already exists — resuming")
        else:
            raise


async def handle(decision: dict) -> None:
    """Replace this with real execution logic. mt-engine never places orders —
    this is the boundary where your side takes over."""
    if decision.get("action") in ACTIONABLE:
        print(
            f"ACTION  {decision['ticker']:<6} {decision['action']:<11} "
            f"conf={decision.get('confidence', 0):.2f} "
            f"price={decision.get('context', {}).get('latest_price_usd')} "
            f"reasons={decision.get('reasons')}"
        )
    else:
        print(f"hold    {decision['ticker']:<6} {decision.get('action')}")


async def main() -> None:
    r = redis.Redis(
        host=os.getenv("REDIS_HOST", "localhost"),
        port=int(os.getenv("REDIS_PORT", "6379")),
        password=os.getenv("REDIS_PASSWORD") or None,
        db=int(os.getenv("REDIS_DB", "0")),
        decode_responses=True,
    )
    await r.ping()
    await ensure_group(r)
    print(f"consuming {STREAM} as {GROUP}/{CONSUMER} — Ctrl-C to stop")

    while True:
        resp = await r.xreadgroup(
            GROUP, CONSUMER, {STREAM: ">"}, count=50, block=5000
        )
        if not resp:
            continue
        for _stream, entries in resp:
            for entry_id, fields in entries:
                try:
                    decision = json.loads(fields["data"])
                    await handle(decision)
                except Exception as e:  # noqa: BLE001 — log and move on
                    print(f"failed to handle {entry_id}: {e}")
                finally:
                    # ACK so this decision isn't redelivered to the group.
                    await r.xack(STREAM, GROUP, entry_id)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
