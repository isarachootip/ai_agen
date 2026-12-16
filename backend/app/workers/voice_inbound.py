"""Voice Note inbound pipeline: download -> S3 -> STT -> Handoff/RAG -> optional TTS."""

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.channels.base import ChannelAdapter, ChannelAPIError, InboundEvent
from app.channels.factory import ChannelAdapterFactory
from app.core.config import Settings
from app.core.logging import get_logger
from app.core.storage import ObjectStorage
from app.core.tenant_context import tenant_scoped_session
from app.models.tenant import BotSetting
from app.rag.embeddings import Embedder
from app.rag.generate import answer
from app.rag.llm import LLMClient
from app.services.handoff import evaluate_pre_llm_handoff, execute_handoff
from app.services.voice_media import store_voice_clip
from app.voice.stt import SpeechToTextClient
from app.voice.tts import TextToSpeechClient
from app.voice.types import AudioClip, VoiceError
from app.workers.line_helpers import save_bot_reply_and_usage, send_line_with_fallback
from app.workers.line_media import LineHandleOutcome
from app.workers.voice_helpers import (
    acquire_and_validate_audio,
    deliver_with_optional_audio,
    save_fallback_bot_reply,
    synthesize_optional_reply,
    update_latest_customer_audio_msg,
)

logger = get_logger("app.workers.voice_inbound")

VOICE_UNREADABLE_REPLY = (
    "ขออภัยค่ะ ระบบไม่สามารถฟังข้อความเสียงนี้ได้ชัดเจน "
    "รบกวนลองพูดใหม่อีกครั้งหรือพิมพ์ข้อความสอบถามได้เลยนะคะ"
)
VOICE_TOO_LARGE_REPLY = (
    "ขออภัยค่ะ ไฟล์เสียงมีขนาดหรือความยาวเกินที่ระบบรองรับ "
    "รบกวนส่งข้อความเสียงสั้นลงหรือพิมพ์สอบถามได้เลยนะคะ"
)


async def handle_voice_event(
    session_factory: async_sessionmaker[AsyncSession],
    embedder: Embedder,
    llm_client: LLMClient,
    settings: Settings,
    *,
    tenant_id: UUID,
    conversation_id: UUID,
    event: InboundEvent,
    adapter: ChannelAdapter,
    alert_factory: ChannelAdapterFactory,
    storage: ObjectStorage | None = None,
    stt_client: SpeechToTextClient | None = None,
    tts_client: TextToSpeechClient | None = None,
    audio_bytes: bytes | None = None,
    audio_mime_type: str | None = None,
) -> LineHandleOutcome:
    """Process one inbound customer voice note through STT, handoff, RAG, and optional TTS."""
    await adapter.show_loading(event.external_user_id, seconds=20)
    try:
        raw_bytes, norm_mime, ext = await acquire_and_validate_audio(
            adapter, event=event, settings=settings,
            audio_bytes=audio_bytes, audio_mime_type=audio_mime_type,
        )
    except (VoiceError, ChannelAPIError) as exc:
        logger.warning("voice_inbound_invalid", tenant_id=str(tenant_id), error=str(exc))
        reply = VOICE_TOO_LARGE_REPLY if "exceeds" in str(exc).lower() else VOICE_UNREADABLE_REPLY
        await save_fallback_bot_reply(
            session_factory, tenant_id=tenant_id, conversation_id=conversation_id, text=reply
        )
        delivery = await send_line_with_fallback(adapter, event=event, text=reply)
        return LineHandleOutcome(
            action="voice_invalid", conversation_id=conversation_id, delivery_method=delivery
        )

    in_key: str | None = None
    if storage is not None:
        in_key = await store_voice_clip(
            storage, tenant_id=tenant_id, conversation_id=conversation_id,
            direction="in", data=raw_bytes, mime_type=norm_mime, ext=ext,
        )

    transcript = ""
    if stt_client is not None:
        try:
            tr = await stt_client.transcribe(
                AudioClip(data=raw_bytes, mime_type=norm_mime, duration_ms=event.media_duration_ms)
            )
            transcript = tr.text.strip()
        except Exception as exc:
            logger.warning("voice_stt_failed", tenant_id=str(tenant_id), error=str(exc))

    if not transcript:
        await update_latest_customer_audio_msg(
            session_factory, tenant_id=tenant_id, conversation_id=conversation_id,
            content="[ข้อความเสียง — ไม่สามารถถอดเสียงได้]", storage_key=in_key,
            duration_ms=event.media_duration_ms,
        )
        await save_fallback_bot_reply(
            session_factory, tenant_id=tenant_id,
            conversation_id=conversation_id, text=VOICE_UNREADABLE_REPLY,
        )
        delivery = await send_line_with_fallback(adapter, event=event, text=VOICE_UNREADABLE_REPLY)
        return LineHandleOutcome(
            action="voice_transcription_failed", conversation_id=conversation_id,
            delivery_method=delivery,
        )

    await update_latest_customer_audio_msg(
        session_factory, tenant_id=tenant_id, conversation_id=conversation_id,
        content=transcript, storage_key=in_key, duration_ms=event.media_duration_ms,
    )

    async with tenant_scoped_session(session_factory, tenant_id) as session:
        bot = (
            await session.execute(select(BotSetting).where(BotSetting.tenant_id == tenant_id))
        ).scalar_one_or_none()
        keywords = (
            list(bot.handoff_keywords)
            if (bot and bot.handoff_keywords)
            else ["แอดมิน", "คุยกับคน", "ติดต่อเจ้าหน้าที่"]
        )
        voice_reply_enabled = bool(bot.voice_reply_enabled) if bot else False
        voice_name = bot.voice_name if bot else "Kore"

    pre_handoff = evaluate_pre_llm_handoff(transcript, keywords)
    if pre_handoff is not None:
        h_res = await execute_handoff(
            session_factory,
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            question=transcript,
            reason=pre_handoff.reason,
            matched_term=pre_handoff.matched_term,
            save_bot_message=True,
            adapter_factory=alert_factory,
            fallback_adapter=adapter,
        )
        delivery = await send_line_with_fallback(adapter, event=event, text=h_res.fallback_message)
        return LineHandleOutcome(
            action=f"handoff_{pre_handoff.reason}",
            conversation_id=conversation_id,
            delivery_method=delivery,
            handoff=True,
            transcript=transcript,
        )

    rag_result = await answer(
        session_factory, embedder, llm_client, settings,
        tenant_id=tenant_id, conversation_id=conversation_id, question=transcript,
    )
    out_key, out_url, out_dur = await synthesize_optional_reply(
        enabled=voice_reply_enabled,
        voice_name=voice_name,
        text=rag_result.text,
        tts_client=tts_client,
        storage=storage,
        settings=settings,
        tenant_id=tenant_id,
        conversation_id=conversation_id,
    )
    await save_bot_reply_and_usage(
        session_factory,
        tenant_id=tenant_id,
        conversation_id=conversation_id,
        rag_result=rag_result,
        media_type="audio" if out_key else None,
        media_storage_key=out_key,
        media_duration_ms=out_dur,
    )
    if rag_result.handoff:
        await execute_handoff(
            session_factory,
            tenant_id=tenant_id,
            conversation_id=conversation_id,
            question=transcript,
            reason="rag_low_confidence",
            matched_term=rag_result.handoff_reason,
            save_bot_message=False,
            adapter_factory=alert_factory,
            fallback_adapter=adapter,
        )
    delivery = await deliver_with_optional_audio(
        adapter, event=event, text=rag_result.text, audio_url=out_url, duration_ms=out_dur
    )
    return LineHandleOutcome(
        action="handoff_rag" if rag_result.handoff else "replied_voice",
        conversation_id=conversation_id,
        delivery_method=delivery,
        handoff=rag_result.handoff,
        transcript=transcript,
    )
