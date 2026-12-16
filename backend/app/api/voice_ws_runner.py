"""WebSocket live session runner helper keeping voice_ws.py concise."""

import contextlib
from uuid import UUID

from fastapi import WebSocket
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.channels.factory import ChannelAdapterFactory
from app.core.config import Settings
from app.core.logging import get_logger
from app.rag.embeddings import Embedder
from app.services.voice_live_bridge import run_websocket_voice_bridge
from app.voice.realtime import (
    LIVE_OUTPUT_SAMPLE_RATE,
    LiveToolExecutor,
    RealtimeSessionConfig,
    RealtimeVoiceProvider,
)

logger = get_logger("app.api.voice_ws")


async def serve_live_voice_ws(
    *,
    websocket: WebSocket,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    adapter_factory: ChannelAdapterFactory,
    embedder: Embedder,
    provider: RealtimeVoiceProvider,
    tenant_id: UUID,
    voice_session_id: UUID,
    conversation_id: UUID | None,
    voice_name: str,
    greeting: str,
    fallback_message: str,
    system_instruction: str,
) -> None:
    """Accept WebSocket, send session_ready handshake, and run bidirectional live bridge."""
    await websocket.accept()
    await websocket.send_json(
        {
            "type": "session_ready",
            "voice_session_id": str(voice_session_id),
            "conversation_id": str(conversation_id) if conversation_id else None,
            "provider": provider.provider_name,
            "voice_name": voice_name,
            "greeting": greeting,
            "sample_rate_out": LIVE_OUTPUT_SAMPLE_RATE,
        }
    )
    tool_executor = LiveToolExecutor(
        session_factory=session_factory,
        embedder=embedder,
        tenant_id=tenant_id,
        conversation_id=conversation_id,
        fallback_message=fallback_message,
        alert_factory=adapter_factory,
    )
    cfg = RealtimeSessionConfig(
        system_instruction=system_instruction,
        voice_name=voice_name,
        greeting=greeting,
        model=provider.model_name,
    )
    try:
        async with provider.open_session(cfg) as live_session:
            await run_websocket_voice_bridge(
                websocket,
                live_session,
                tool_executor,
                session_factory=session_factory,
                tenant_id=tenant_id,
                voice_session_id=voice_session_id,
                conversation_id=conversation_id,
                model=provider.model_name,
                max_session_seconds=settings.voice_live_max_session_seconds,
            )
    except Exception as exc:
        logger.warning("live_voice_session_failed", tenant_id=str(tenant_id), error=str(exc))
        with contextlib.suppress(Exception):
            await websocket.send_json(
                {
                    "type": "error",
                    "code": "provider_error",
                    "message": "เชื่อมต่อระบบเสียงไม่สำเร็จ",
                }
            )
    finally:
        with contextlib.suppress(Exception):
            await websocket.close()
