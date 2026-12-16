"""Daemon entrypoint for EchoSea v3: migrations, identity seed, console/health server, and SnowLuma WS loop."""

import asyncio
import logging
import signal
from pathlib import Path

from echosea.app.config import RuntimeConfig
from echosea.app.console_api import ConsoleServer
from echosea.app.runtime import EchoSeaRuntime
from echosea.domain.state import CircadianConfig
from echosea.cognition.dreamer import DreamConsolidator
from echosea.cognition.feedback import FeedbackObserver
from echosea.cognition.identity_resolver import IdentityResolver
from echosea.cognition.prompt_loader import PromptLoader
from echosea.cognition.sensory_buffer import SensoryBuffer
from echosea.cognition.speaker import SpeakerEngine
from echosea.cognition.subconscious import SubconsciousStream
from echosea.cognition.world_sense import WorldSenseEngine
from echosea.infra.adapters.qq_guard import QQGuard
from echosea.infra.adapters.snowluma import SnowLumaAdapter
from echosea.infra.adapters.sticker_repo import StickerRepo
from echosea.infra.db.pg_store import PostgresStorage
from echosea.infra.db.redis_state import RedisSensoryCache
from echosea.infra.embedding import OpenAICompatEmbedding
from echosea.infra.identity_seed import seed_identities_from_yaml
from echosea.infra.media_clients import DoubaoSeedICLTTS, OpenAICompatVision
from echosea.infra.memory_store import InMemoryStorage
from echosea.infra.router import OpenAICompatRouter
from echosea.infra.web_client import LiveWebSense
from echosea.ports.clock import SystemClock
from echosea.ports.storage import StoragePort

logger = logging.getLogger("echosea.main")


async def _apply_pg_migrations(pg_storage: PostgresStorage, migrations_dir: Path, fallback_sql: Path) -> None:
    sql_files = sorted(migrations_dir.glob("*.sql")) if migrations_dir.is_dir() else []
    if not sql_files and fallback_sql.exists():
        sql_files = [fallback_sql]
    for sql_path in sql_files:
        sql = sql_path.read_text(encoding="utf-8")
        async with pg_storage._pool.connection() as conn:  # noqa: SLF001
            await conn.execute(sql)
        logger.info("Applied idempotent PostgreSQL migration: %s", sql_path.name)


async def run_daemon(cfg: RuntimeConfig | None = None) -> None:
    config = cfg or RuntimeConfig.load()
    logging.basicConfig(
        level=getattr(logging, config.log_level, logging.INFO),
        format="%(asctime)s | %(levelname)-5s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    clock = SystemClock()
    embedder = OpenAICompatEmbedding(config.models_yaml_path)
    pg_storage: PostgresStorage | None = None
    storage: StoragePort
    if config.pg_dsn:
        pg_storage = await PostgresStorage.from_dsn(config.pg_dsn, embedder=embedder)
        await _apply_pg_migrations(pg_storage, config.migrations_dir, config.migrations_sql_path)
        storage = pg_storage
        logger.info("Connected isolated PostgreSQL storage (echosea_v3)")
    else:
        storage = InMemoryStorage()
        logger.warning("ECHOSEA_V3_PG_DSN unset; running with InMemoryStorage (non-persistent)")

    redis_cache: RedisSensoryCache | None = None
    if config.redis_url:
        redis_cache = RedisSensoryCache.from_url(
            config.redis_url,
            db=config.redis_db,
            prefix=config.redis_prefix,
        )
        logger.info("Connected isolated Redis cache (db=%d, prefix=%s)", config.redis_db, config.redis_prefix)

    seeded = await seed_identities_from_yaml(storage, clock, config.identities_yaml_path)
    logger.info("Day-1 identity seed loaded %d profile(s) from %s", seeded, config.identities_yaml_path.name)

    guard = QQGuard.from_config(config.qq_guard_cfg, clock=clock, redis_cache=redis_cache)
    gateway = SnowLumaAdapter(
        http_base_url=config.snowluma_http_url,
        ws_url=config.snowluma_ws_url,
        access_token=config.snowluma_access_token,
        http_access_token=config.snowluma_http_access_token,
        clock=clock,
        guard=guard,
        shadow_mode=config.shadow_mode,
        qzone_enabled=config.qzone_enabled,
    )

    router = OpenAICompatRouter(config.models_yaml_path)
    prompts = PromptLoader(config.prompts_dir)
    web = LiveWebSense(feed_urls=config.surf_feeds, search_strategy=config.search_strategy)
    world_sense = WorldSenseEngine(web=web, router=router, storage=storage, clock=clock, prompts=prompts, redis_cache=redis_cache)
    buffer = SensoryBuffer()
    subconscious = SubconsciousStream(
        router=router,
        storage=storage,
        clock=clock,
        prompts=prompts,
        world_sense=world_sense,
        persona_name=config.persona_name,
        self_aliases=config.self_aliases,
        persona_anchors=config.persona_anchors,
    )
    speaker = SpeakerEngine(
        router=router,
        gateway=gateway,
        storage=storage,
        sensory_buffer=buffer,
        clock=clock,
        prompts=prompts,
        persona_name=config.persona_name,
        self_aliases=config.self_aliases,
    )
    feedback = FeedbackObserver(router=router, storage=storage, clock=clock, prompts=prompts)
    dreamer = DreamConsolidator(
        router=router,
        storage=storage,
        clock=clock,
        prompts=prompts,
        persona_name=config.persona_name,
        auto_approve_proposals=config.auto_approve_proposals,
    )
    vision = OpenAICompatVision(config.models_yaml_path)
    sticker_repo = StickerRepo(
        storage_dir=config.sticker_dir,
        vision=vision,
        guard=guard,
        clock=clock,
        max_items=config.sticker_max_items,
        storage=storage,
    )
    loaded_stickers = await sticker_repo.load_from_storage()
    if loaded_stickers:
        logger.info("Loaded %d sticker(s) from PostgreSQL sticker_library", loaded_stickers)
    tts = DoubaoSeedICLTTS(resource_id=config.tts_resource_id, voice_mode=config.voice_mode)

    runtime = EchoSeaRuntime(
        clock=clock,
        storage=storage,
        gateway=gateway,
        identity_resolver=IdentityResolver(storage),
        sensory_buffer=buffer,
        subconscious=subconscious,
        speaker=speaker,
        feedback_observer=feedback,
        world_sense=world_sense,
        dreamer=dreamer,
        sticker_repo=sticker_repo,
        vision=vision,
        tts=tts,
        guard=guard,
        redis_cache=redis_cache,
        router=router,
        models_yaml_path=config.models_yaml_path,
        circadian=CircadianConfig(
            sleep_start_hour=int(config.circadian_cfg.get("sleep_start_hour", 2)),
            sleep_start_minute=int(config.circadian_cfg.get("sleep_start_minute", 30)),
            wake_hour=int(config.circadian_cfg.get("wake_hour", 7)),
            wake_minute=int(config.circadian_cfg.get("wake_minute", 0)),
        ),
        feedback_delay_seconds=config.feedback_delay_seconds,
        surf_interval_seconds=config.surf_interval_seconds,
        surf_feeds=config.surf_feeds,
        proactive_bubble_enabled=config.proactive_bubble_enabled,
        proactive_check_interval_seconds=config.proactive_check_interval_seconds,
        proactive_min_energy=config.proactive_min_energy,
        proactive_min_battery=config.proactive_min_battery,
        proactive_min_idle_minutes=config.proactive_min_idle_minutes,
        proactive_cold_cooldown_hours=config.proactive_cold_cooldown_hours,
    )

    console = ConsoleServer(
        runtime=runtime,
        host=config.health_host,
        port=config.health_port,
        ui_token=config.ui_token,
        static_dir=config.web_dist_dir,
    )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    await runtime.start()
    await console.start()
    ws_task = asyncio.create_task(gateway.listen_ws(runtime.on_event, stop_event=stop_event))
    try:
        await stop_event.wait()
    finally:
        logger.info("Shutting down EchoSea v3 daemon...")
        ws_task.cancel()
        await asyncio.gather(ws_task, return_exceptions=True)
        await console.stop()
        await runtime.stop()
        if redis_cache is not None:
            await redis_cache.close()
        if pg_storage is not None:
            await pg_storage.close()


def run() -> None:
    asyncio.run(run_daemon())


if __name__ == "__main__":
    run()
