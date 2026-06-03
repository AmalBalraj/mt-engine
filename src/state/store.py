from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import redis.asyncio as redis

from src.models.inbound import InboundMarketSnapshot

WINDOW_5M_MS = 5 * 60 * 1000
WINDOW_10M_MS = 10 * 60 * 1000
WINDOW_15M_MS = 15 * 60 * 1000
WINDOW_1H_MS = 60 * 60 * 1000

# Sources we track per ticker for the confluence bonus. Matches mt-scraper's
# `source` values on social:raw. Anything else falls through to the aggregate
# sentiment set but never contributes to confluence.
KNOWN_SOURCES = ("twitter", "telegram", "reddit")


@dataclass
class SentimentWindows:
    """Rolling-window aggregates over engine:sentiment:{ticker}."""

    avg_5m: float = 0.0
    avg_15m: float = 0.0
    avg_1h: float = 0.0
    momentum_5m: float = 0.0
    count_5m: int = 0
    count_15m: int = 0
    count_1h: int = 0

    def to_hash_mapping(self) -> dict[str, str]:
        return {
            "sentiment_avg_5m": _fmt(self.avg_5m),
            "sentiment_avg_15m": _fmt(self.avg_15m),
            "sentiment_avg_1h": _fmt(self.avg_1h),
            "sentiment_momentum_5m": _fmt(self.momentum_5m),
            "mention_count_5m": str(self.count_5m),
            "mention_count_15m": str(self.count_15m),
            "mention_count_1h": str(self.count_1h),
        }


@dataclass
class MarketWindows:
    """Rolling-window deltas over engine:market:{ticker}."""

    latest_price_usd: float | None = None
    latest_volume_24h: float | None = None
    latest_liquidity_usd: float | None = None
    latest_buy_sell_ratio: float | None = None
    price_change_5m: float | None = None
    price_change_1h: float | None = None

    def to_hash_mapping(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        if self.price_change_5m is not None:
            mapping["price_change_5m"] = _fmt(self.price_change_5m)
        if self.price_change_1h is not None:
            mapping["price_change_1h"] = _fmt(self.price_change_1h)
        return mapping


@dataclass
class SourceCounts:
    """Per-source 5-minute mention counts, used by the confluence bonus."""

    counts: dict[str, int]
    avg_sentiment: dict[str, float]

    def to_hash_mapping(self) -> dict[str, str]:
        # Store as compact JSON so the scorer reads one field, not three.
        return {
            "source_breakdown_5m": json.dumps(self.counts, separators=(",", ":")),
            "source_sentiment_5m": json.dumps(
                {k: round(v, 6) for k, v in self.avg_sentiment.items()},
                separators=(",", ":"),
            ),
        }


class TickerStateStore:
    """
    Per-ticker state backed by Redis hashes keyed `engine:state:{ticker}`.

    Phase 1 fields tracked:
      - mentions:{source} — rolling-since-startup mention counters per social source
      - latest_price_usd / volume_24h / liquidity_usd / buy_sell_ratio / price_change_24h
      - market_updated_at
      - last_decision / last_decision_at

    Phase 2 additions:
      - engine:sentiment:{ticker} sorted set (score=ts_ms, member=JSON of
        sentiment/weight/post_id) for the last hour of scored posts.
      - hash fields: sentiment_avg_{5m,15m,1h}, sentiment_momentum_5m,
        mention_count_{5m,15m,1h} kept fresh by record_sentiment / refresh.
    """

    KEY_PREFIX = "engine:state"
    SENTIMENT_PREFIX = "engine:sentiment"
    MARKET_PREFIX = "engine:market"
    MENTIONS_PREFIX = "engine:mentions"
    MANIPULATION_PREFIX = "engine:manipulation"
    # Risk-gate counters. Routed through the store (not hardcoded in the gate)
    # so the backtest store can namespace them under engine:backtest:* — otherwise
    # backtest runs leak quota into live state and accumulate across runs.
    QUOTA_PREFIX = "engine:quota"
    BLOCKED_PREFIX = "engine:gate:blocked"

    def __init__(self, redis_client: redis.Redis):
        self.redis = redis_client

    @classmethod
    def key(cls, ticker: str) -> str:
        return f"{cls.KEY_PREFIX}:{ticker}"

    @classmethod
    def sentiment_key(cls, ticker: str) -> str:
        return f"{cls.SENTIMENT_PREFIX}:{ticker}"

    @classmethod
    def per_source_sentiment_key(cls, ticker: str, source: str) -> str:
        return f"{cls.SENTIMENT_PREFIX}:{ticker}:{source}"

    @classmethod
    def market_key(cls, ticker: str) -> str:
        return f"{cls.MARKET_PREFIX}:{ticker}"

    @classmethod
    def mentions_key(cls, ticker: str) -> str:
        return f"{cls.MENTIONS_PREFIX}:{ticker}"

    @classmethod
    def manipulation_key(cls, ticker: str) -> str:
        return f"{cls.MANIPULATION_PREFIX}:{ticker}"

    async def record_social_mention(self, ticker: str, source: str) -> None:
        key = self.key(ticker)
        async with self.redis.pipeline(transaction=False) as pipe:
            pipe.hincrby(key, f"mentions:{source}", 1)
            pipe.hincrby(key, "mentions:total", 1)
            pipe.hset(key, "last_social_at", _now_iso())
            await pipe.execute()

    async def record_market_snapshot(
        self,
        ticker: str,
        snap: InboundMarketSnapshot,
        *,
        now_ms: int | None = None,
    ) -> None:
        mapping: dict[str, str] = {"market_updated_at": _now_iso()}
        if snap.price_usd is not None:
            mapping["latest_price_usd"] = str(snap.price_usd)
        if snap.volume_24h is not None:
            mapping["volume_24h"] = str(snap.volume_24h)
        if snap.liquidity_usd is not None:
            mapping["liquidity_usd"] = str(snap.liquidity_usd)
        if snap.buy_sell_ratio is not None:
            mapping["buy_sell_ratio"] = str(snap.buy_sell_ratio)
        if snap.price_change_24h is not None:
            mapping["price_change_24h"] = str(snap.price_change_24h)
        await self.redis.hset(self.key(ticker), mapping=mapping)

        # Append to the per-ticker market sorted set so the scorer can compute
        # price_change_5m / 1h on tick. Eviction window matches sentiment (1h).
        if snap.price_usd is None:
            return
        ts_ms = now_ms if now_ms is not None else _now_ms()
        member = json.dumps(
            {
                "price_usd": float(snap.price_usd),
                "volume_24h": float(snap.volume_24h) if snap.volume_24h is not None else None,
                "liquidity_usd": float(snap.liquidity_usd) if snap.liquidity_usd is not None else None,
                "buy_sell_ratio": float(snap.buy_sell_ratio) if snap.buy_sell_ratio is not None else None,
            },
            separators=(",", ":"),
            sort_keys=True,
        )
        zkey = self.market_key(ticker)
        async with self.redis.pipeline(transaction=False) as pipe:
            pipe.zadd(zkey, {member: ts_ms})
            pipe.zremrangebyscore(zkey, 0, ts_ms - WINDOW_1H_MS - 1)
            await pipe.execute()

    async def record_decision(self, ticker: str, action: str, timestamp: datetime) -> None:
        await self.redis.hset(
            self.key(ticker),
            mapping={
                "last_decision": action,
                "last_decision_at": timestamp.astimezone(timezone.utc).isoformat(),
            },
        )

    async def record_nonhold_decision(
        self, ticker: str, action: str, now_ms: int
    ) -> None:
        """
        Stamp the most recent *non-HOLD* decision (action + epoch-ms) on the
        state hash. The risk gate reads these back to enforce the
        same-direction cooldown. Kept separate from `record_decision` so the
        cooldown clock only resets on decisions that actually escaped the gate.
        """
        await self.redis.hset(
            self.key(ticker),
            mapping={
                "last_nonhold_action": action,
                "last_nonhold_at_ms": str(int(now_ms)),
            },
        )

    async def compute_price_gap(
        self, ticker: str, now_ms: int | None = None
    ) -> tuple[float, float] | None:
        """
        Return `(gap_pct, dt_seconds)` between the two most recent market
        snapshots, or None if fewer than two exist (or prices are unusable).

        `gap_pct` is the absolute percent change (e.g. 12.5 for a 12.5% move);
        `dt_seconds` is the wall-clock gap between the two snapshots. The risk
        gate flags bad market data when a large gap happened over a short
        interval (>MAX_PRICE_GAP_PCT in <60s).
        """
        zkey = self.market_key(ticker)
        raw = await self.redis.zrevrange(zkey, 0, 1, withscores=True)
        if len(raw) < 2:
            return None
        (latest_m, latest_ts), (prev_m, prev_ts) = raw[0], raw[1]
        try:
            latest = json.loads(_decode(latest_m))
            prev = json.loads(_decode(prev_m))
        except (ValueError, TypeError):
            return None
        latest_price = _to_float(latest.get("price_usd"))
        prev_price = _to_float(prev.get("price_usd"))
        if latest_price is None or not prev_price:
            return None
        gap_pct = abs(latest_price - prev_price) / abs(prev_price) * 100.0
        dt_seconds = (float(latest_ts) - float(prev_ts)) / 1000.0
        return (gap_pct, dt_seconds)

    async def get_snapshot(self, ticker: str) -> dict[str, str]:
        raw = await self.redis.hgetall(self.key(ticker))
        return {_decode(k): _decode(v) for k, v in raw.items()}

    # ----- manipulation-detector inputs / outputs -----

    async def record_mention(
        self,
        ticker: str,
        post_id: str,
        source: str,
        credibility: float,
        text_signature: str,
        *,
        now_ms: int | None = None,
    ) -> None:
        """
        Append a lightweight *mention* record to `engine:mentions:{ticker}` for
        the manipulation detector. Unlike the sentiment set, this records EVERY
        watchlist mention (including VADER-neutral ones) — manipulation is a
        function of posting behaviour, not sentiment. Members carry the author
        credibility, source, and a normalized-text signature so the detector
        can spot new-account bursts, copy-paste clusters, and source
        monocultures without re-reading post bodies.

        Entries older than 10 minutes are evicted (the detector only ever looks
        back 5 minutes; the extra slack bounds memory without losing the window).
        """
        ts_ms = now_ms if now_ms is not None else _now_ms()
        member = json.dumps(
            {
                "id": post_id,
                "src": source,
                "cred": float(credibility),
                "h": text_signature,
            },
            separators=(",", ":"),
            sort_keys=True,
        )
        zkey = self.mentions_key(ticker)
        async with self.redis.pipeline(transaction=False) as pipe:
            pipe.zadd(zkey, {member: ts_ms})
            pipe.zremrangebyscore(zkey, 0, ts_ms - WINDOW_10M_MS - 1)
            await pipe.execute()

    async def get_recent_mentions(
        self, ticker: str, *, window_ms: int = WINDOW_5M_MS, now_ms: int | None = None
    ) -> list[dict]:
        """Return mention records within the trailing `window_ms` window."""
        ts_ms = now_ms if now_ms is not None else _now_ms()
        zkey = self.mentions_key(ticker)
        raw = await self.redis.zrangebyscore(zkey, ts_ms - window_ms, ts_ms)
        mentions: list[dict] = []
        for member in raw:
            try:
                mentions.append(json.loads(_decode(member)))
            except (ValueError, TypeError):
                continue
        return mentions

    async def set_manipulation_flag(
        self, ticker: str, reasons: list[str], ttl_seconds: int
    ) -> None:
        """
        Set the manipulation flag for `ticker` as a TTL'd key
        (`engine:manipulation:{ticker}`) so it expires automatically after
        `ttl_seconds` unless the detector re-sets it. The risk gate reads this
        back (via `get_manipulation`) and forces HOLD while it's live.
        """
        payload = json.dumps(
            {"flag": True, "reasons": list(reasons), "set_at": _now_iso()},
            separators=(",", ":"),
        )
        await self.redis.set(self.manipulation_key(ticker), payload, ex=ttl_seconds)

    async def get_manipulation(self, ticker: str) -> tuple[bool, list[str]]:
        """Return (flagged, reasons). flagged is False once the key has expired."""
        raw = await self.redis.get(self.manipulation_key(ticker))
        if raw is None:
            return False, []
        try:
            data = json.loads(_decode(raw))
        except (ValueError, TypeError):
            return False, []
        return bool(data.get("flag")), list(data.get("reasons") or [])

    async def record_sentiment(
        self,
        ticker: str,
        sentiment: float,
        weight: float,
        post_id: str,
        *,
        source: str | None = None,
        now_ms: int | None = None,
    ) -> None:
        """
        Append a scored post to the per-ticker sorted set, evict entries
        older than 1h. The member encodes everything we need to recompute
        the windowed averages later.

        If `source` is given, the post is also appended to a per-source
        sorted set `engine:sentiment:{ticker}:{source}` so the confluence
        bonus can ask "did ≥2 sources move in the same direction in the
        last 5 minutes?" without re-scanning every post.
        """
        ts_ms = now_ms if now_ms is not None else _now_ms()
        member = json.dumps(
            {"s": float(sentiment), "w": float(weight), "id": post_id},
            separators=(",", ":"),
            sort_keys=True,
        )
        zkey = self.sentiment_key(ticker)
        async with self.redis.pipeline(transaction=False) as pipe:
            pipe.zadd(zkey, {member: ts_ms})
            pipe.zremrangebyscore(zkey, 0, ts_ms - WINDOW_1H_MS - 1)
            if source:
                src_key = self.per_source_sentiment_key(ticker, source)
                pipe.zadd(src_key, {member: ts_ms})
                pipe.zremrangebyscore(src_key, 0, ts_ms - WINDOW_1H_MS - 1)
            await pipe.execute()

    async def compute_sentiment_windows(
        self, ticker: str, *, now_ms: int | None = None
    ) -> SentimentWindows:
        """
        Read the per-ticker sorted set once and bucket entries into
        5m / 15m / 1h windows, plus the 5–10m prior window for momentum.
        Weighted means use the per-entry `weight` (author credibility).
        """
        ts_ms = now_ms if now_ms is not None else _now_ms()
        zkey = self.sentiment_key(ticker)
        # Pull the 1h window once; the smaller windows are filtered in Python.
        raw = await self.redis.zrangebyscore(
            zkey,
            ts_ms - WINDOW_1H_MS,
            ts_ms,
            withscores=True,
        )
        entries = []
        for member, score in raw:
            try:
                data = json.loads(_decode(member))
            except (ValueError, TypeError):
                continue
            entries.append((float(score), float(data.get("s", 0.0)), float(data.get("w", 0.0))))

        cur_5m: list[tuple[float, float]] = []
        prev_5m: list[tuple[float, float]] = []
        in_15m: list[tuple[float, float]] = []
        in_1h: list[tuple[float, float]] = []
        for score, s, w in entries:
            age = ts_ms - score
            if 0 <= age <= WINDOW_5M_MS:
                cur_5m.append((s, w))
            elif WINDOW_5M_MS < age <= 2 * WINDOW_5M_MS:
                prev_5m.append((s, w))
            if 0 <= age <= WINDOW_15M_MS:
                in_15m.append((s, w))
            if 0 <= age <= WINDOW_1H_MS:
                in_1h.append((s, w))

        avg_5m = _weighted_mean(cur_5m)
        avg_15m = _weighted_mean(in_15m)
        avg_1h = _weighted_mean(in_1h)
        # Momentum is only meaningful when *both* halves have data — otherwise
        # we'd be measuring "current 5m vs. zero" which falsely reads as a
        # huge jump from rest.
        if cur_5m and prev_5m:
            momentum = avg_5m - _weighted_mean(prev_5m)
        else:
            momentum = 0.0

        return SentimentWindows(
            avg_5m=avg_5m,
            avg_15m=avg_15m,
            avg_1h=avg_1h,
            momentum_5m=momentum,
            count_5m=len(cur_5m),
            count_15m=len(in_15m),
            count_1h=len(in_1h),
        )

    async def write_sentiment_windows(
        self, ticker: str, windows: SentimentWindows
    ) -> None:
        await self.redis.hset(self.key(ticker), mapping=windows.to_hash_mapping())

    async def refresh_sentiment(
        self, ticker: str, *, now_ms: int | None = None
    ) -> SentimentWindows:
        """Recompute the windows and persist them. Returns the fresh values."""
        windows = await self.compute_sentiment_windows(ticker, now_ms=now_ms)
        await self.write_sentiment_windows(ticker, windows)
        return windows

    async def compute_market_windows(
        self, ticker: str, *, now_ms: int | None = None
    ) -> MarketWindows:
        """
        Compute price_change_5m / 1h from the per-ticker market sorted set.

        Reference price for each change is the *oldest* entry within the
        target window. Returns None for a change if there's no anchor old
        enough yet (e.g., engine just started, only one snapshot stored).
        """
        ts_ms = now_ms if now_ms is not None else _now_ms()
        zkey = self.market_key(ticker)
        raw = await self.redis.zrangebyscore(
            zkey,
            ts_ms - WINDOW_1H_MS,
            ts_ms,
            withscores=True,
        )
        entries: list[tuple[float, dict]] = []
        for member, score in raw:
            try:
                data = json.loads(_decode(member))
            except (ValueError, TypeError):
                continue
            entries.append((float(score), data))

        if not entries:
            return MarketWindows()

        latest_ts, latest = entries[-1]
        latest_price = _to_float(latest.get("price_usd"))
        latest_volume = _to_float(latest.get("volume_24h"))
        latest_liq = _to_float(latest.get("liquidity_usd"))
        latest_ratio = _to_float(latest.get("buy_sell_ratio"))

        def _change(window_ms: int) -> float | None:
            cutoff = ts_ms - window_ms
            anchor_price: float | None = None
            for score, data in entries:
                if score <= cutoff:
                    anchor_price = _to_float(data.get("price_usd"))
                elif score < latest_ts:
                    # No entry old enough; the oldest entry within window
                    # is still a sensible anchor when the engine just started.
                    if anchor_price is None:
                        anchor_price = _to_float(data.get("price_usd"))
                else:
                    break
            if anchor_price is None or latest_price is None:
                return None
            if anchor_price == 0:
                return None
            return (latest_price - anchor_price) / anchor_price

        return MarketWindows(
            latest_price_usd=latest_price,
            latest_volume_24h=latest_volume,
            latest_liquidity_usd=latest_liq,
            latest_buy_sell_ratio=latest_ratio,
            price_change_5m=_change(WINDOW_5M_MS),
            price_change_1h=_change(WINDOW_1H_MS),
        )

    async def write_market_windows(self, ticker: str, windows: MarketWindows) -> None:
        mapping = windows.to_hash_mapping()
        if mapping:
            await self.redis.hset(self.key(ticker), mapping=mapping)

    async def refresh_market(
        self, ticker: str, *, now_ms: int | None = None
    ) -> MarketWindows:
        windows = await self.compute_market_windows(ticker, now_ms=now_ms)
        await self.write_market_windows(ticker, windows)
        return windows

    async def compute_source_breakdown(
        self, ticker: str, *, now_ms: int | None = None
    ) -> SourceCounts:
        """
        Per-source 5m mention count + weighted-mean sentiment. Used by the
        confluence bonus to check whether ≥2 sources agree on the direction.
        """
        ts_ms = now_ms if now_ms is not None else _now_ms()
        counts: dict[str, int] = {}
        avg_sentiment: dict[str, float] = {}
        for source in KNOWN_SOURCES:
            zkey = self.per_source_sentiment_key(ticker, source)
            raw = await self.redis.zrangebyscore(
                zkey,
                ts_ms - WINDOW_5M_MS,
                ts_ms,
            )
            entries: list[tuple[float, float]] = []
            for member in raw:
                try:
                    data = json.loads(_decode(member))
                except (ValueError, TypeError):
                    continue
                entries.append((float(data.get("s", 0.0)), float(data.get("w", 0.0))))
            counts[source] = len(entries)
            avg_sentiment[source] = _weighted_mean(entries) if entries else 0.0
        return SourceCounts(counts=counts, avg_sentiment=avg_sentiment)

    async def write_source_breakdown(self, ticker: str, breakdown: SourceCounts) -> None:
        await self.redis.hset(self.key(ticker), mapping=breakdown.to_hash_mapping())

    async def refresh_source_breakdown(
        self, ticker: str, *, now_ms: int | None = None
    ) -> SourceCounts:
        breakdown = await self.compute_source_breakdown(ticker, now_ms=now_ms)
        await self.write_source_breakdown(ticker, breakdown)
        return breakdown


def _weighted_mean(entries: list[tuple[float, float]]) -> float:
    if not entries:
        return 0.0
    total_w = sum(max(w, 0.0) for _, w in entries)
    if total_w <= 0:
        # All weights zero — fall back to unweighted mean so the signal
        # isn't silently dropped just because credibility data is missing.
        return sum(s for s, _ in entries) / len(entries)
    return sum(s * max(w, 0.0) for s, w in entries) / total_w


def _now_ms() -> int:
    return int(time.time() * 1000)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _decode(value) -> str:
    return value.decode() if isinstance(value, (bytes, bytearray)) else value


def _fmt(value: float) -> str:
    # Hash values are stored as strings; use a stable repr that round-trips
    # to float() cleanly.
    return f"{float(value):.6f}"


def _to_float(value) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


__all__ = [
    "TickerStateStore",
    "SentimentWindows",
    "MarketWindows",
    "SourceCounts",
    "KNOWN_SOURCES",
    "WINDOW_5M_MS",
]
