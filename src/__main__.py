"""
Entry point for the decision engine.

    python3 -m src
"""
import asyncio
import logging
import signal

from config.settings import EngineSettings
from src.consumers.base import StreamConsumer
from src.consumers.market import MarketMessageHandler
from src.consumers.social import SocialMessageHandler
from src.health.heartbeat import HeartbeatEmitter
from src.health.server import HealthServer
from src.logging_config import configure_logging
from src.manipulation.config import ManipulationConfig
from src.manipulation.detector import ManipulationDetector
from src.publisher.publisher import DecisionPublisher
from src.publisher.scored import ScoredPostPublisher
from src.redis_client import build_redis_client
from src.scoring.loop import ScoringLoop
from src.scoring.risk_config import RiskConfig
from src.scoring.risk_gate import RiskSanityGate
from src.scoring.decision_mapper import DecisionThresholds
from src.scoring.scorer import CompositeScorer
from src.scoring.weights import ScoringWeights
from src.sentiment.batcher import FinBertBatcher
from src.sentiment.finbert import FinBertScorer
from src.sentiment.llm import LlmEscalator
from src.sentiment.vader import VaderScorer
from src.state.store import TickerStateStore
from src.watchlist import load_tickers

SOCIAL_STREAM = "social:raw"
MARKET_STREAM = "market:raw"

logger = logging.getLogger("main")


async def main() -> None:
    settings = EngineSettings()
    configure_logging(settings.log_level)

    tickers = load_tickers(settings.watchlist_file)
    watchlist = set(tickers)
    logger.info(f"Loaded {len(tickers)} tickers from {settings.watchlist_file}")

    redis_client = build_redis_client(settings.redis)
    await redis_client.ping()
    logger.info(f"Redis connected to {settings.redis.host}:{settings.redis.port}")

    store = TickerStateStore(redis_client)
    heartbeat = HeartbeatEmitter(redis_client, ttl=settings.heartbeat_ttl_seconds)
    publisher = DecisionPublisher(redis_client)
    scored_publisher = ScoredPostPublisher(redis_client)
    risk_config = RiskConfig.from_yaml(settings.risk_file)
    gate = RiskSanityGate(redis_client, store, risk_config)
    logger.info(
        f"Risk gate config from {settings.risk_file}: "
        f"min_liquidity_usd={risk_config.min_liquidity_usd}, "
        f"cooldown_minutes={risk_config.cooldown_minutes}, "
        f"max_daily_decisions_per_ticker={risk_config.max_daily_decisions_per_ticker}, "
        f"max_price_gap_pct={risk_config.max_price_gap_pct}"
    )
    weights = ScoringWeights.from_yaml(settings.weights_file)
    logger.info(
        f"Weights loaded from {settings.weights_file}: "
        f"sentiment={weights.w1_sentiment}, velocity={weights.w2_velocity}, "
        f"momentum={weights.w3_price_momentum}, confluence={weights.w4_confluence}, "
        f"manipulation={weights.w5_manipulation}"
    )
    from src.scoring.decision_mapper import DecisionThresholds

    thresholds = DecisionThresholds(
        strong_buy=settings.decision_strong_buy_threshold,
        buy=settings.decision_buy_threshold,
        sell=settings.decision_sell_threshold,
        strong_sell=settings.decision_strong_sell_threshold,
    )
    logger.info(
        f"Decision thresholds: BUY>={thresholds.buy} STRONG_BUY>={thresholds.strong_buy} "
        f"SELL<={thresholds.sell} STRONG_SELL<={thresholds.strong_sell}"
    )

    scorer = CompositeScorer(weights)
    sentiment_scorer = VaderScorer()

    # Tier 2 — FinBERT (loaded once; CPU). Wrapped in a micro-batcher so a
    # busy stream is scored in batches rather than one ~50ms post at a time.
    finbert_batcher: FinBertBatcher | None = None
    if settings.finbert_enabled:
        finbert = FinBertScorer()
        finbert_batcher = FinBertBatcher(
            finbert.score_batch,
            batch_size=settings.finbert_batch_size,
            max_wait_seconds=settings.finbert_batch_wait_seconds,
        )
        await finbert_batcher.start()
        logger.info(
            f"FinBERT enabled (batch_size={settings.finbert_batch_size}, "
            f"max_wait={settings.finbert_batch_wait_seconds}s)"
        )
    else:
        logger.info("FinBERT disabled — VADER-only sentiment")

    # Tier 3 — LLM escalation (optional, off by default).
    llm_escalator: LlmEscalator | None = None
    if settings.llm_escalation_enabled:
        provider = settings.llm_provider.lower()
        if provider in ("deepseek", "openai"):
            from src.sentiment.openai_compat import OpenAICompatClient

            api_key = settings.deepseek_api_key or settings.anthropic_api_key
            client = OpenAICompatClient(
                api_key=api_key,
                base_url=settings.llm_base_url,
            )
        else:
            from anthropic import AsyncAnthropic

            client = AsyncAnthropic(api_key=settings.anthropic_api_key or None)
        llm_escalator = LlmEscalator(
            client=client,
            redis=redis_client,
            daily_cap=settings.llm_daily_cap,
            model=settings.llm_model,
            provider=provider,
        )
        logger.info(
            f"LLM escalation ENABLED (provider={provider}, model={settings.llm_model}, "
            f"daily_cap={settings.llm_daily_cap}, "
            f"engagement_threshold={settings.llm_escalation_engagement_threshold})"
        )
    else:
        logger.info("LLM escalation disabled")

    social_consumer = StreamConsumer(
        redis_client=redis_client,
        stream_key=SOCIAL_STREAM,
        group=settings.consumer_group,
        consumer_name=f"{settings.consumer_name}-social",
        component_name="social-consumer",
        handler=SocialMessageHandler(
            store=store,
            watchlist=watchlist,
            scorer=sentiment_scorer,
            scored_publisher=scored_publisher,
            finbert_batcher=finbert_batcher,
            llm_escalator=llm_escalator,
            llm_enabled=settings.llm_escalation_enabled,
            llm_engagement_threshold=settings.llm_escalation_engagement_threshold,
        ),
        heartbeat=heartbeat,
        # Dispatch a read batch concurrently so posts accumulate in the FinBERT
        # batcher and get scored in a single forward pass.
        concurrent=settings.finbert_enabled,
    )
    market_consumer = StreamConsumer(
        redis_client=redis_client,
        stream_key=MARKET_STREAM,
        group=settings.consumer_group,
        consumer_name=f"{settings.consumer_name}-market",
        component_name="market-consumer",
        handler=MarketMessageHandler(store, watchlist),
        heartbeat=heartbeat,
    )
    thresholds = DecisionThresholds.from_env()
    logger.info(
        f"Decision thresholds: strong_buy={thresholds.strong_buy}, "
        f"buy={thresholds.buy}, sell={thresholds.sell}, "
        f"strong_sell={thresholds.strong_sell}"
    )
    scoring_loop = ScoringLoop(
        store=store,
        scorer=scorer,
        gate=gate,
        publisher=publisher,
        heartbeat=heartbeat,
        tickers=tickers,
        interval_seconds=settings.scoring_interval_seconds,
        thresholds=thresholds,
    )

    # Manipulation detector — background task; sets TTL'd manipulation flags
    # the risk gate reads. Not a /healthz-gating component (it emits its own
    # heartbeat for observability only).
    detector: ManipulationDetector | None = None
    if settings.manipulation_enabled:
        manip_config = ManipulationConfig.from_yaml(settings.manipulation_file)
        detector = ManipulationDetector(
            store=store,
            tickers=tickers,
            config=manip_config,
            heartbeat=heartbeat,
        )
        logger.info(
            f"Manipulation detector enabled (interval={manip_config.interval_seconds}s, "
            f"ttl={manip_config.manipulation_ttl_seconds}s)"
        )
    else:
        logger.info("Manipulation detector disabled")

    health_server = HealthServer(redis_client, port=settings.health_port)
    await health_server.start()
    logger.info(f"Health server on :{settings.health_port}")

    tasks: list[asyncio.Task] = [
        asyncio.create_task(social_consumer.start(), name="social-consumer"),
        asyncio.create_task(market_consumer.start(), name="market-consumer"),
        asyncio.create_task(scoring_loop.start(), name="scoring-loop"),
    ]
    if detector is not None:
        tasks.append(
            asyncio.create_task(detector.start(), name="manipulation-detector")
        )
    logger.info(f"Started {len(tasks)} engine tasks")

    loop = asyncio.get_event_loop()
    stop_event = asyncio.Event()

    def shutdown() -> None:
        logger.info("Shutdown signal received")
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, shutdown)

    await stop_event.wait()

    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    if finbert_batcher is not None:
        await finbert_batcher.stop()
    await health_server.stop()
    await redis_client.aclose()
    logger.info("Shutdown complete")


if __name__ == "__main__":
    asyncio.run(main())