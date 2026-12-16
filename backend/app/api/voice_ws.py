"""Real-time Voicebot WebSocket endpoints (Public Web Widget + Dashboard Playground)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.voice_ws_runner import serve_live_voice_ws
from app.api.widget_voice import enforce_widget_origin, load_widget_meta
from app.channels.factory import ChannelAdapterFactory
from app.core.config import Settings
from app.core.security import AuthContext, UserRole, require_roles, resolve_auth_context
from app.rag.embeddings import Embedder, create_embedder
from app.schemas.voice import VoiceSessionListResponse
from app.services.rate_limit import RateLimiter
from app.services.voice_sessions import (
    LiveVoiceAccessError,
    bootstrap_live_voice_session,
    list_voice_sessions,
)
from app.voice.realtime import RealtimeVoiceProvider, resolve_realtime_voice_provider

VOICE_ADMIN_ROLES: tuple[UserRole, ...] = ("owner", "admin")


def create_voice_ws_router(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    rate_limiter: RateLimiter,
    adapter_factory: ChannelAdapterFactory,
    embedder: Embedder | None = None,
    voice_provider: RealtimeVoiceProvider | None = None,
) -> APIRouter:
    """Build WS /widget/{id}/live, WS /playground/live, and GET /voice/sessions routes."""
    router = APIRouter(tags=["voice-live"])
    resolved_emb: Embedder | None = embedder
    resolved_provider: RealtimeVoiceProvider | None = voice_provider

    def _get_deps() -> tuple[Embedder, RealtimeVoiceProvider]:
        nonlocal resolved_emb, resolved_provider
        if resolved_emb is None:
            resolved_emb = create_embedder(settings)
        if resolved_provider is None:
            resolved_provider = resolve_realtime_voice_provider(settings)
        return resolved_emb, resolved_provider

    admin_auth = require_roles(
        session_factory=session_factory, settings=settings, allowed_roles=VOICE_ADMIN_ROLES
    )
    AdminDep = Annotated[AuthContext, Depends(admin_auth)]

    @router.get("/voice/sessions", response_model=VoiceSessionListResponse)
    async def get_voice_sessions(
        auth: AdminDep,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> VoiceSessionListResponse:
        items = await list_voice_sessions(session_factory, tenant_id=auth.tenant_id, limit=limit)
        return VoiceSessionListResponse(items=items)

    @router.websocket("/widget/{channel_id}/live")
    async def widget_live_voice(
        websocket: WebSocket,
        channel_id: UUID,
        visitor_id: Annotated[str, Query(min_length=3, max_length=128)],
        customer_name: Annotated[str | None, Query(max_length=120)] = None,
    ) -> None:
        origin = websocket.headers.get("origin")
        try:
            meta = await load_widget_meta(session_factory, channel_id=channel_id, settings=settings)
            enforce_widget_origin(origin, meta.allowed_origins)
        except HTTPException:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return

        rl = await rate_limiter.check(
            f"voice_live:{meta.tenant_id}:{channel_id}:{visitor_id.strip()}",
            limit=max(5, settings.rate_limit_customer_per_minute),
        )
        if not rl.allowed:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return

        emb, provider = _get_deps()
        try:
            boot = await bootstrap_live_voice_session(
                session_factory,
                tenant_id=meta.tenant_id,
                source="web_live",
                provider=provider.provider_name,
                model=provider.model_name,
                channel_id=channel_id,
                external_user_id=visitor_id.strip(),
                customer_name=customer_name,
                require_realtime_flag=True,
            )
        except LiveVoiceAccessError as exc:
            await websocket.accept()
            await websocket.send_json({"type": "error", "code": exc.code, "message": exc.message})
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return

        await serve_live_voice_ws(
            websocket=websocket,
            session_factory=session_factory,
            settings=settings,
            adapter_factory=adapter_factory,
            embedder=emb,
            provider=provider,
            tenant_id=boot.tenant_id,
            voice_session_id=boot.voice_session_id,
            conversation_id=boot.conversation_id,
            voice_name=boot.voice_name,
            greeting=boot.greeting,
            fallback_message=boot.fallback_message,
            system_instruction=boot.system_instruction,
        )

    @router.websocket("/playground/live")
    async def playground_live_voice(
        websocket: WebSocket,
        token: Annotated[str, Query(min_length=10)],
    ) -> None:
        try:
            auth = await resolve_auth_context(
                token, session_factory=session_factory, settings=settings
            )
        except HTTPException:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return
        if auth.role not in VOICE_ADMIN_ROLES:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return

        emb, provider = _get_deps()
        try:
            boot = await bootstrap_live_voice_session(
                session_factory,
                tenant_id=auth.tenant_id,
                source="playground_live",
                provider=provider.provider_name,
                model=provider.model_name,
                external_user_id=f"playground:{auth.email}",
                require_realtime_flag=False,
            )
        except LiveVoiceAccessError as exc:
            await websocket.accept()
            await websocket.send_json({"type": "error", "code": exc.code, "message": exc.message})
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return

        await serve_live_voice_ws(
            websocket=websocket,
            session_factory=session_factory,
            settings=settings,
            adapter_factory=adapter_factory,
            embedder=emb,
            provider=provider,
            tenant_id=boot.tenant_id,
            voice_session_id=boot.voice_session_id,
            conversation_id=None,
            voice_name=boot.voice_name,
            greeting=boot.greeting,
            fallback_message=boot.fallback_message,
            system_instruction=boot.system_instruction,
        )

    return router
