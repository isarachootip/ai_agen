"""Helper utilities for Web Chat Widget metadata lookup and voice upload handling."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.channels.base import InboundEvent
from app.channels.web import WebWidgetChannelAdapter
from app.core.config import Settings
from app.core.crypto import decrypt_credentials
from app.core.storage import ObjectStorage
from app.core.tenant_context import resolve_channel_tenant, tenant_scoped_session
from app.models.messaging import Channel
from app.models.tenant import BotSetting, Tenant
from app.rag.embeddings import Embedder
from app.rag.llm import LLMClient
from app.schemas.widget import WidgetSendResponse
from app.services.debounce import InMemoryBurstDebouncer
from app.services.rate_limit import RateLimiter
from app.voice import (
    MockSTTClient,
    MockTTSClient,
    SpeechToTextClient,
    TextToSpeechClient,
    create_stt_client,
    create_tts_client,
)
from app.workers.line_inbound import handle_line_event


def enforce_widget_origin(origin: str | None, allowed_csv: str) -> None:
    """Reject widget requests whose Origin header is outside the channel's allowlist."""
    allowed = [o.strip().rstrip("/").lower() for o in allowed_csv.split(",") if o.strip()]
    if not allowed:
        return
    req_origin = (origin or "").strip().rstrip("/").lower()
    if req_origin not in allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Origin is not allowed for this web chat widget",
        )


@dataclass(frozen=True)
class WidgetMeta:
    """Resolved public configuration and tenant ownership for an active web widget."""

    tenant_id: UUID
    shop_name: str
    greeting: str
    accent_color: str
    allowed_origins: str
    realtime_voice_enabled: bool = False


async def load_widget_meta(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    channel_id: UUID,
    settings: Settings,
) -> WidgetMeta:
    """Resolve active web channel metadata under FORCE RLS."""
    async with session_factory() as lookup, lookup.begin():
        tenant_id = await resolve_channel_tenant(lookup, channel_id)
    if tenant_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Widget not found")
    async with tenant_scoped_session(session_factory, tenant_id) as session:
        ch = (
            await session.execute(
                select(Channel).where(
                    Channel.id == channel_id,
                    Channel.tenant_id == tenant_id,
                    Channel.type == "web",
                    Channel.active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if ch is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Widget not found")
        creds = decrypt_credentials(ch.credentials_encrypted, fernet_key=settings.fernet_key)
        bot = (
            await session.execute(select(BotSetting).where(BotSetting.tenant_id == tenant_id))
        ).scalar_one_or_none()
        tenant = (
            await session.execute(select(Tenant).where(Tenant.id == tenant_id))
        ).scalar_one()
        shop_name = bot.shop_name if bot else tenant.name
        greeting = bot.greeting if bot else "สวัสดีค่ะ มีอะไรให้ช่วยดูแลสอบถามได้เลยนะคะ"
        return WidgetMeta(
            tenant_id=tenant_id,
            shop_name=shop_name,
            greeting=greeting,
            accent_color=creds.get("accent_color", "#0f766e"),
            allowed_origins=creds.get("allowed_origins", ""),
            realtime_voice_enabled=bool(bot.realtime_voice_enabled) if bot else False,
        )


def resolve_voice_clients(
    settings: Settings,
    stt_client: SpeechToTextClient | None,
    tts_client: TextToSpeechClient | None,
) -> tuple[SpeechToTextClient | None, TextToSpeechClient | None]:
    """Lazily initialize STT/TTS clients with safe dev/test mock fallback."""
    resolved_stt = stt_client
    if resolved_stt is None:
        try:
            resolved_stt = create_stt_client(settings)
        except ValueError:
            resolved_stt = MockSTTClient() if settings.app_env in {"development", "test"} else None
    resolved_tts = tts_client
    if resolved_tts is None:
        try:
            resolved_tts = create_tts_client(settings)
        except ValueError:
            resolved_tts = MockTTSClient() if settings.app_env in {"development", "test"} else None
    return resolved_stt, resolved_tts


async def process_widget_voice_upload(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    embedder: Embedder,
    llm_client: LLMClient,
    settings: Settings,
    rate_limiter: RateLimiter,
    storage: ObjectStorage | None,
    stt_client: SpeechToTextClient | None,
    tts_client: TextToSpeechClient | None,
    tenant_id: UUID,
    channel_id: UUID,
    visitor_id: str,
    customer_name: str | None,
    duration_ms: int | None,
    file: UploadFile,
) -> WidgetSendResponse:
    """Validate uploaded browser voice clip and run the shared voice RAG pipeline."""
    cleaned_vid = visitor_id.strip()
    if len(cleaned_vid) < 3 or len(cleaned_vid) > 128:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="visitor_id must be 3..128 characters",
        )
    raw_bytes = await file.read(settings.voice_max_bytes + 1)
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Audio file is empty",
        )
    if len(raw_bytes) > settings.voice_max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Audio file exceeds maximum size limit",
        )
    mime = (file.content_type or "audio/webm").split(";")[0].strip() or "audio/webm"
    adapter = WebWidgetChannelAdapter(visitor_name=customer_name)
    event = InboundEvent(
        event_id=f"web-voice-{uuid4().hex}",
        external_user_id=cleaned_vid,
        message_type="audio",
        text=None,
        reply_token=None,
        timestamp_ms=0,
        media_mime_type=mime,
        media_duration_ms=duration_ms,
    )
    outcome = await handle_line_event(
        session_factory,
        embedder,
        llm_client,
        InMemoryBurstDebouncer(),
        settings,
        tenant_id=tenant_id,
        channel_id=channel_id,
        event=event,
        adapter=adapter,
        rate_limiter=rate_limiter,
        storage=storage,
        stt_client=stt_client,
        tts_client=tts_client,
        audio_bytes=raw_bytes,
        audio_mime_type=mime,
    )
    return WidgetSendResponse(
        conversation_id=outcome.conversation_id,
        action=outcome.action,
        reply=adapter.last_pushed_text,
        handoff=outcome.handoff,
        transcript=outcome.transcript,
        audio_url=adapter.last_pushed_audio_url,
        audio_duration_ms=adapter.last_pushed_duration_ms,
    )
