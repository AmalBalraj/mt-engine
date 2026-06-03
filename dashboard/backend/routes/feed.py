"""Social feed API — reads scored posts from `social:scored` stream."""

import json
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, Query
from redis.asyncio import Redis

from ..redis_client import get_redis_dep
from ..schemas import ScoredPost

router = APIRouter(prefix="/api/feed", tags=["feed"])

SOCIAL_SCORED_KEY = "social:scored"


@router.get("", response_model=list[ScoredPost])
async def get_social_feed(
    redis: Redis = Depends(get_redis_dep),
    count: int = Query(default=50, ge=1, le=500),
    source: str = Query(default="", description="Filter: twitter, reddit, telegram"),
):
    """Recent scored social posts, newest first."""
    entries = await redis.xrevrange(SOCIAL_SCORED_KEY, count=count)
    posts = []

    for entry_id, fields in entries:
        raw = fields.get("data", "{}")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue

        # Parse timestamp from stream id
        ts_str = entry_id.split("-")[0]
        ts = None
        try:
            ts = datetime.fromtimestamp(int(ts_str) / 1000.0, tz=timezone.utc)
        except (ValueError, TypeError):
            pass

        post_source = data.get("source", "unknown")
        if source and post_source.lower() != source.lower():
            continue

        # Extract text snippet
        text = data.get("text", "") or data.get("content", "") or data.get("title", "")
        text_snippet = text[:200] if text else None

        posts.append(ScoredPost(
            post_id=data.get("post_id", entry_id),
            tickers=data.get("tickers", []) or [],
            sentiment=float(data.get("sentiment", 0)),
            confidence=float(data.get("confidence", 0)),
            model_used=data.get("model_used", "vader"),
            source=post_source,
            text_snippet=text_snippet,
            timestamp=ts or data.get("timestamp"),
        ))
        if len(posts) >= count:
            break

    return posts
