"""Focused helpers for inbound Voice Note storage, TTS synthesis, and audio delivery."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.channels.base import (
    AudioCapableAdapter,
    ChannelAdapter,
    ChannelAPIError,
    InboundEvent,
    ReplyTokenExpiredError,
)
from app.core.config import Settings
from app.core.logging import get_logger
from app.core.storage import ObjectStorage
from app.core.tenant_context import tenant_scoped_session
from app.models.messaging import Conversation, Message
from app.services.voice_media import (
    build_public_voice_url,
    store_voice_clip,
    validate_audio_clip,
)
from app.voice.tts import TextToSpeechClient
from app.voice.types import VoiceError
from app.workers.line_helpers import send_line_with_fallback

logger = get_logger("app.workers.voice_inbound")


async def acquire_and_validate_audio(
    adapter: ChannelAdapter,
    *,
    event: InboundEvent,
    settings: Settings,
    audio_bytes: bytes | None,
    audio_mime_type: str | None,
) -> tuple[bytes, str, str]:
    """Download (or accept uploaded) voice bytes and validate size, duration, and MIME."""
    if audio_bytes is not None:
        raw_bytes = audio_bytes
        raw_mime = audio_mime_type or event.media_mime_type or "audio/webm"
    elif isinstance(adapter, AudioCapableAdapter):
        raw_bytes, raw_mime = await adapter.download_media(
            media_id=event.media_id,
            media_url=event.media_url,
            max_bytes=settings.voice_max_bytes,
        )
    else:
        raise VoiceError("Channel adapter does not support audio download")

    norm_mime, ext = validate_audio_clip(
        raw_bytes,
        raw_mime,
        max_bytes=settings.voice_max_bytes,
        duration_ms=event.media_duration_ms,
        max_duration_ms=settings.voice_max_duration_ms,
    )
    return raw_bytes, norm_mime, ext


async def update_latest_customer_audio_msg(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: UUID,
    conversation_id: UUID,
    content: str,
    storage_key: str | None,
    duration_ms: int | None,
) -> None:
    """Attach storage key and transcript text onto the customer's persisted audio message."""
    async with tenant_scoped_session(session_factory, tenant_id) as session:
        msg = (
            await session.execute(
                select(Message)
                .where(
                    Message.tenant_id == tenant_id,
                    Message.conversation_id == conversation_id,
                    Message.role == "customer",
                )
                .order_by(Message.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if msg is not None:
            msg.content = content
            msg.media_type = "audio"
            if storage_key is not None:
                msg.media_storage_key = storage_key
            if duration_ms is not None:
                msg.media_duration_ms = duration_ms


async def save_fallback_bot_reply(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: UUID,
    conversation_id: UUID,
    text: str,
) -> None:
    """Persist a polite fallback bot reply when audio cannot be processed."""
    async with tenant_scoped_session(session_factory, tenant_id) as session:
        session.add(
            Message(
                tenant_id=tenant_id,
                conversation_id=conversation_id,
                role="bot",
                content=text,
            )
        )
        conv = (
            await session.execute(select(Conversation).where(Conversation.id == conversation_id))
        ).scalar_one()
        conv.last_message_at = datetime.now(UTC)


async def synthesize_optional_reply(
    *,
    enabled: bool,
    voice_name: str,
    text: str,
    tts_client: TextToSpeechClient | None,
    storage: ObjectStorage | None,
    settings: Settings,
    tenant_id: UUID,
    conversation_id: UUID,
) -> tuple[str | None, str | None, int | None]:
    """Synthesize bot reply to audio and return `(storage_key, public_url, duration_ms)`."""
    if not enabled or tts_client is None or storage is None or not text.strip():
        return None, None, None
    try:
        synth = await tts_client.synthesize(text, voice_name=voice_name)
        key = await store_voice_clip(
            storage,
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            direction="out",
            data=synth.data,
            mime_type=synth.mime_type,
            ext=synth.file_ext,
        )
        url = build_public_voice_url(key, mime_type=synth.mime_type, settings=settings)
        return key, url, synth.duration_ms
    except Exception as exc:
        logger.warning("voice_tts_failed_fallback_text", tenant_id=str(tenant_id), error=str(exc))
        return None, None, None


async def deliver_with_optional_audio(
    adapter: ChannelAdapter,
    *,
    event: InboundEvent,
    text: str,
    audio_url: str | None,
    duration_ms: int | None,
) -> str:
    """Deliver text + audio reply when available, degrading cleanly to text-only on API error."""
    if audio_url and duration_ms and isinstance(adapter, AudioCapableAdapter):
        try:
            if event.reply_token:
                try:
                    await adapter.send_audio_reply(
                        event.reply_token, text=text, audio_url=audio_url, duration_ms=duration_ms
                    )
                    return "reply_audio"
                except ReplyTokenExpiredError:
                    pass
            await adapter.send_audio_push(
                event.external_user_id, text=text, audio_url=audio_url, duration_ms=duration_ms
            )
            return "push_audio"
        except ChannelAPIError as exc:
            logger.warning("voice_audio_delivery_fallback_text", error=str(exc))
    return await send_line_with_fallback(adapter, event=event, text=text)
