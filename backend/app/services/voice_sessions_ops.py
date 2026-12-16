"""Write/read persistence helpers for live voice turns and VoiceSession summaries."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.tenant_context import tenant_scoped_session
from app.models.messaging import Conversation, Message
from app.models.voice import VoiceSession
from app.schemas.voice import VoiceSessionItemResponse, VoiceSessionStatus
from app.services.quota import increment_monthly_usage
from app.services.quota_alerts import emit_quota_threshold_warnings


async def persist_live_turn(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: UUID,
    voice_session_id: UUID,
    conversation_id: UUID | None,
    customer_text: str,
    bot_text: str,
    model: str,
) -> None:
    """Save spoken customer/bot turn transcripts to Inbox and increment monthly usage."""
    now = datetime.now(UTC)
    async with tenant_scoped_session(session_factory, tenant_id) as session:
        vs = (
            await session.execute(
                select(VoiceSession).where(
                    VoiceSession.id == voice_session_id,
                    VoiceSession.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if vs is not None:
            vs.turn_count += 1

        if conversation_id is not None:
            if customer_text.strip():
                session.add(
                    Message(
                        tenant_id=tenant_id,
                        conversation_id=conversation_id,
                        role="customer",
                        content=customer_text.strip(),
                        media_type="audio",
                    )
                )
            if bot_text.strip():
                session.add(
                    Message(
                        tenant_id=tenant_id,
                        conversation_id=conversation_id,
                        role="bot",
                        content=bot_text.strip(),
                        media_type="audio",
                        model=model,
                    )
                )
            conv = (
                await session.execute(
                    select(Conversation).where(Conversation.id == conversation_id)
                )
            ).scalar_one_or_none()
            if conv is not None:
                conv.last_message_at = now

        if bot_text.strip():
            await increment_monthly_usage(
                session, tenant_id=tenant_id, input_tokens=0, output_tokens=0
            )
            await emit_quota_threshold_warnings(session, tenant_id=tenant_id)


async def finish_voice_session(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: UUID,
    voice_session_id: UUID,
    status: VoiceSessionStatus,
    duration_seconds: int,
    handoff_triggered: bool,
) -> None:
    """Record final status, duration, and end timestamp for a completed voice session."""
    async with tenant_scoped_session(session_factory, tenant_id) as session:
        vs = (
            await session.execute(
                select(VoiceSession).where(
                    VoiceSession.id == voice_session_id,
                    VoiceSession.tenant_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if vs is not None:
            vs.status = status
            vs.ended_at = datetime.now(UTC)
            vs.duration_seconds = max(0, duration_seconds)
            vs.handoff_triggered = handoff_triggered


async def list_voice_sessions(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: UUID,
    limit: int = 50,
) -> list[VoiceSessionItemResponse]:
    """List recent real-time voice sessions for the tenant under FORCE RLS."""
    async with tenant_scoped_session(session_factory, tenant_id) as session:
        rows = (
            await session.execute(
                select(VoiceSession)
                .where(VoiceSession.tenant_id == tenant_id)
                .order_by(VoiceSession.started_at.desc())
                .limit(limit)
            )
        ).scalars().all()
    return [
        VoiceSessionItemResponse(
            id=r.id,
            channel_id=r.channel_id,
            conversation_id=r.conversation_id,
            source=r.source,
            status=r.status,
            provider=r.provider,
            model=r.model,
            voice_name=r.voice_name,
            external_caller_id=r.external_caller_id,
            started_at=r.started_at,
            ended_at=r.ended_at,
            duration_seconds=r.duration_seconds,
            turn_count=r.turn_count,
            handoff_triggered=r.handoff_triggered,
        )
        for r in rows
    ]
