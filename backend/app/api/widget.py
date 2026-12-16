"""Public embeddable Web Chat Widget API reusing the shared RAG/handoff/inbox pipeline."""

from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, File, Form, Header, Query, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.widget_script import render_widget_embed_js
from app.api.widget_voice import (
    enforce_widget_origin,
    load_widget_meta,
    process_widget_voice_upload,
    resolve_voice_clients,
)
from app.channels.base import InboundEvent
from app.channels.web import WebWidgetChannelAdapter
from app.core.config import Settings
from app.core.storage import ObjectStorage
from app.core.tenant_context import tenant_scoped_session
from app.models.messaging import Conversation, Message
from app.rag.embeddings import Embedder, create_embedder
from app.rag.llm import LLMClient, create_llm_client
from app.schemas.widget import (
    WidgetConfigResponse,
    WidgetMessageItem,
    WidgetMessagesResponse,
    WidgetSendRequest,
    WidgetSendResponse,
)
from app.services.debounce import InMemoryBurstDebouncer
from app.services.rate_limit import RateLimiter
from app.services.voice_media import build_public_voice_url
from app.voice import SpeechToTextClient, TextToSpeechClient
from app.workers.line_inbound import handle_line_event


def create_widget_router(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    rate_limiter: RateLimiter,
    embedder: Embedder | None = None,
    llm_client: LLMClient | None = None,
    storage: ObjectStorage | None = None,
    stt_client: SpeechToTextClient | None = None,
    tts_client: TextToSpeechClient | None = None,
) -> APIRouter:
    """Build public embeddable web chat widget endpoints backed by FORCE RLS."""
    router = APIRouter(prefix="/widget", tags=["widget"])
    resolved_emb: Embedder | None = embedder
    resolved_llm: LLMClient | None = llm_client
    resolved_stt: SpeechToTextClient | None = stt_client
    resolved_tts: TextToSpeechClient | None = tts_client

    def _get_rag() -> tuple[Embedder, LLMClient]:
        nonlocal resolved_emb, resolved_llm
        if resolved_emb is None:
            resolved_emb = create_embedder(settings)
        if resolved_llm is None:
            resolved_llm = create_llm_client(settings)
        return resolved_emb, resolved_llm

    def _get_voice() -> tuple[SpeechToTextClient | None, TextToSpeechClient | None]:
        nonlocal resolved_stt, resolved_tts
        resolved_stt, resolved_tts = resolve_voice_clients(settings, resolved_stt, resolved_tts)
        return resolved_stt, resolved_tts

    @router.get("/{channel_id}/config", response_model=WidgetConfigResponse)
    async def get_widget_config(
        channel_id: UUID,
        origin: str | None = Header(default=None, alias="Origin"),
    ) -> WidgetConfigResponse:
        meta = await load_widget_meta(session_factory, channel_id=channel_id, settings=settings)
        enforce_widget_origin(origin, meta.allowed_origins)
        return WidgetConfigResponse(
            channel_id=channel_id,
            shop_name=meta.shop_name,
            greeting=meta.greeting,
            accent_color=meta.accent_color,
            realtime_voice_enabled=meta.realtime_voice_enabled,
        )

    @router.get("/{channel_id}/embed.js")
    async def get_widget_embed_js(channel_id: UUID) -> Response:
        meta = await load_widget_meta(session_factory, channel_id=channel_id, settings=settings)
        js = render_widget_embed_js(
            api_base_url=settings.public_api_base_url,
            channel_id=channel_id,
            shop_name=meta.shop_name,
            greeting=meta.greeting,
            accent_color=meta.accent_color,
            realtime_voice_enabled=meta.realtime_voice_enabled,
        )
        return Response(content=js, media_type="application/javascript; charset=utf-8")

    @router.post("/{channel_id}/messages", response_model=WidgetSendResponse)
    async def send_widget_message(
        channel_id: UUID,
        body: WidgetSendRequest,
        origin: str | None = Header(default=None, alias="Origin"),
    ) -> WidgetSendResponse:
        meta = await load_widget_meta(session_factory, channel_id=channel_id, settings=settings)
        enforce_widget_origin(origin, meta.allowed_origins)
        emb, llm = _get_rag()
        adapter = WebWidgetChannelAdapter(visitor_name=body.customer_name)
        event = InboundEvent(
            event_id=f"web-{uuid4().hex}",
            external_user_id=body.visitor_id.strip(),
            message_type="text",
            text=body.text.strip(),
            reply_token=None,
            timestamp_ms=0,
        )
        outcome = await handle_line_event(
            session_factory, emb, llm, InMemoryBurstDebouncer(), settings,
            tenant_id=meta.tenant_id, channel_id=channel_id, event=event,
            adapter=adapter, rate_limiter=rate_limiter,
        )
        return WidgetSendResponse(
            conversation_id=outcome.conversation_id,
            action=outcome.action,
            reply=adapter.last_pushed_text,
            handoff=outcome.handoff,
        )

    @router.post("/{channel_id}/voice", response_model=WidgetSendResponse)
    async def send_widget_voice(
        channel_id: UUID,
        visitor_id: Annotated[str, Form()],
        file: Annotated[UploadFile, File()],
        customer_name: Annotated[str | None, Form()] = None,
        duration_ms: Annotated[int | None, Form()] = None,
        origin: str | None = Header(default=None, alias="Origin"),
    ) -> WidgetSendResponse:
        meta = await load_widget_meta(session_factory, channel_id=channel_id, settings=settings)
        enforce_widget_origin(origin, meta.allowed_origins)
        emb, llm = _get_rag()
        stt, tts = _get_voice()
        return await process_widget_voice_upload(
            session_factory=session_factory, embedder=emb, llm_client=llm, settings=settings,
            rate_limiter=rate_limiter, storage=storage, stt_client=stt, tts_client=tts,
            tenant_id=meta.tenant_id, channel_id=channel_id, visitor_id=visitor_id,
            customer_name=customer_name, duration_ms=duration_ms, file=file,
        )

    @router.get("/{channel_id}/messages", response_model=WidgetMessagesResponse)
    async def list_widget_messages(
        channel_id: UUID,
        visitor_id: Annotated[str, Query(min_length=3, max_length=128)],
        origin: str | None = Header(default=None, alias="Origin"),
    ) -> WidgetMessagesResponse:
        meta = await load_widget_meta(session_factory, channel_id=channel_id, settings=settings)
        enforce_widget_origin(origin, meta.allowed_origins)
        tenant_id = meta.tenant_id
        async with tenant_scoped_session(session_factory, tenant_id) as session:
            conv = (
                await session.execute(
                    select(Conversation).where(
                        Conversation.tenant_id == tenant_id,
                        Conversation.channel_id == channel_id,
                        Conversation.external_user_id == visitor_id.strip(),
                    )
                )
            ).scalar_one_or_none()
            if conv is None:
                return WidgetMessagesResponse(conversation_id=None, mode="bot", items=[])
            msgs = (
                await session.execute(
                    select(Message)
                    .where(Message.tenant_id == tenant_id, Message.conversation_id == conv.id)
                    .order_by(Message.created_at.asc())
                    .limit(100)
                )
            ).scalars().all()
            items = [
                WidgetMessageItem(
                    id=m.id,
                    role=m.role,
                    content=m.content,
                    media_type=m.media_type,
                    audio_url=(
                        build_public_voice_url(m.media_storage_key, settings=settings)
                        if (m.media_type == "audio" and m.media_storage_key)
                        else None
                    ),
                    media_duration_ms=m.media_duration_ms,
                )
                for m in msgs
            ]
            return WidgetMessagesResponse(conversation_id=conv.id, mode=conv.mode, items=items)

    return router
