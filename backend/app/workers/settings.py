"""ARQ worker settings and lifecycle hooks for background jobs."""

from collections.abc import Callable, Coroutine
from typing import ClassVar

from arq import cron
from arq.connections import RedisSettings
from arq.cron import CronJob
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import get_settings
from app.core.database import create_engine_from_url, create_session_factory
from app.core.logging import configure_logging, get_logger
from app.core.observability import init_sentry
from app.core.storage import S3ObjectStorage
from app.rag.embeddings import create_embedder
from app.rag.llm import create_llm_client
from app.services.debounce import RedisBurstDebouncer
from app.services.omise import HttpxOmiseClient, OmiseClient
from app.services.omise_mock import MockOmiseClient
from app.services.rate_limit import RedisRateLimiter
from app.voice import MockSTTClient, MockTTSClient, create_stt_client, create_tts_client
from app.workers.auto_return import auto_return_inactive_conversations_job
from app.workers.billing_cron import daily_billing_sweep_job
from app.workers.ingest import ingest_document_job
from app.workers.line_inbound import process_line_event_job
from app.workers.pdpa_cron import purge_expired_pdpa_messages_job

WorkerTask = Callable[..., Coroutine[object, object, object]]


async def worker_ping(_ctx: dict[str, object]) -> str:
    """Lightweight diagnostic task proving the ARQ worker can process jobs."""
    return "pong"


async def on_startup(ctx: dict[str, object]) -> None:
    """Initialize logging, Sentry, DB pool, Redis debouncer/rate-limiter, storage, RAG, Omise."""
    settings = get_settings()
    configure_logging(settings.log_level)
    settings.validate_production_readiness()
    init_sentry(settings)
    engine = create_engine_from_url(settings.database_url)
    redis_client = Redis.from_url(settings.redis_url, decode_responses=True)
    omise_client: OmiseClient = (
        HttpxOmiseClient(secret_key=settings.omise_secret_key)
        if settings.omise_secret_key
        else MockOmiseClient()
    )
    ctx["settings"] = settings
    ctx["engine"] = engine
    ctx["redis_client"] = redis_client
    ctx["session_factory"] = create_session_factory(engine)
    ctx["storage"] = S3ObjectStorage.from_settings(settings)
    ctx["embedder"] = create_embedder(settings)
    ctx["llm_client"] = create_llm_client(settings)
    try:
        ctx["stt_client"] = create_stt_client(settings)
    except ValueError:
        ctx["stt_client"] = MockSTTClient() if settings.app_env in {"development", "test"} else None
    try:
        ctx["tts_client"] = create_tts_client(settings)
    except ValueError:
        ctx["tts_client"] = MockTTSClient() if settings.app_env in {"development", "test"} else None
    ctx["debouncer"] = RedisBurstDebouncer(redis_client)
    ctx["rate_limiter"] = RedisRateLimiter(redis_client)
    ctx["omise_client"] = omise_client
    get_logger("app.workers").info(
        "arq_worker_startup",
        env=settings.app_env,
        embedding_provider=settings.embedding_provider,
        llm_provider=settings.llm_provider,
    )


async def on_shutdown(ctx: dict[str, object]) -> None:
    """Cleanly dispose async DB and Redis connections on worker shutdown."""
    redis_client = ctx.get("redis_client")
    if isinstance(redis_client, Redis):
        await redis_client.aclose()
    engine = ctx.get("engine")
    if isinstance(engine, AsyncEngine):
        await engine.dispose()
    get_logger("app.workers").info("arq_worker_shutdown")


class WorkerSettings:
    """ARQ entrypoint (`arq app.workers.settings.WorkerSettings`)."""

    functions: ClassVar[list[WorkerTask]] = [
        worker_ping,
        ingest_document_job,
        process_line_event_job,
    ]
    cron_jobs: ClassVar[list[CronJob]] = [
        cron(auto_return_inactive_conversations_job, minute={0, 15, 30, 45}),
        cron(daily_billing_sweep_job, hour=1, minute=0),
        cron(purge_expired_pdpa_messages_job, hour=2, minute=0),
    ]
    on_startup = on_startup
    on_shutdown = on_shutdown
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
