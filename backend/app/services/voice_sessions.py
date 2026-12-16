"""Tenant-isolated bootstrap service for opening real-time VoiceSessions."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.tenant_context import tenant_scoped_session
from app.models.messaging import Conversation
from app.models.tenant import BotSetting, Tenant
from app.models.voice import VoiceSession
from app.schemas.voice import VoiceSessionSource
from app.services.handoff import DEFAULT_FALLBACK_MESSAGE
from app.services.quota import check_tenant_eligibility
from app.services.voice_sessions_ops import (
    finish_voice_session,
    list_voice_sessions,
    persist_live_turn,
)
from app.voice.realtime_tools import build_live_voice_system_instruction

__all__ = [
    "LiveVoiceAccessError",
    "LiveVoiceBootstrap",
    "bootstrap_live_voice_session",
    "finish_voice_session",
    "list_voice_sessions",
    "persist_live_turn",
]


@dataclass(frozen=True)
class LiveVoiceBootstrap:
    """Validated tenant context required to open a live voice session."""

    tenant_id: UUID
    voice_session_id: UUID
    conversation_id: UUID | None
    shop_name: str
    greeting: str
    fallback_message: str
    voice_name: str
    system_instruction: str


class LiveVoiceAccessError(PermissionError):
    """Raised when a tenant is ineligible or has realtime voice disabled."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


async def bootstrap_live_voice_session(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: UUID,
    source: VoiceSessionSource,
    provider: str,
    model: str,
    channel_id: UUID | None = None,
    external_user_id: str | None = None,
    customer_name: str | None = None,
    require_realtime_flag: bool = True,
) -> LiveVoiceBootstrap:
    """Verify tenant eligibility, upsert conversation if needed, and create VoiceSession."""
    now = datetime.now(UTC)
    async with tenant_scoped_session(session_factory, tenant_id) as session:
        eligibility = await check_tenant_eligibility(session, tenant_id=tenant_id)
        if not eligibility.allowed:
            raise LiveVoiceAccessError(
                eligibility.reason or "ineligible",
                "โควตาข้อความหมดหรือแพ็กเกจหมดอายุ กรุณาตรวจสอบหน้า Billing",
            )

        tenant = (
            await session.execute(select(Tenant).where(Tenant.id == tenant_id))
        ).scalar_one()
        bot = (
            await session.execute(select(BotSetting).where(BotSetting.tenant_id == tenant_id))
        ).scalar_one_or_none()
        if require_realtime_flag and not (bot and bot.realtime_voice_enabled):
            raise LiveVoiceAccessError(
                "realtime_voice_disabled",
                "ร้านค้ายังไม่ได้เปิดใช้งานระบบโทรคุยเสียงสด (Real-time Voicebot)",
            )

        shop_name = bot.shop_name if bot else tenant.name
        tone = bot.tone if bot else "สุภาพ เป็นกันเอง (ค่ะ)"
        greeting = bot.greeting if bot else "สวัสดีค่ะ มีอะไรให้ช่วยดูแลสอบถามได้เลยนะคะ"
        fallback = bot.fallback_message if bot else DEFAULT_FALLBACK_MESSAGE
        extra = bot.extra_instructions if bot else ""
        keywords = list(bot.handoff_keywords) if (bot and bot.handoff_keywords) else []
        voice_name = bot.voice_name if bot else "Kore"

        conv_id: UUID | None = None
        if channel_id is not None and external_user_id:
            conv = (
                await session.execute(
                    select(Conversation).where(
                        Conversation.tenant_id == tenant_id,
                        Conversation.channel_id == channel_id,
                        Conversation.external_user_id == external_user_id,
                    )
                )
            ).scalar_one_or_none()
            if conv is None:
                conv = Conversation(
                    tenant_id=tenant_id,
                    channel_id=channel_id,
                    external_user_id=external_user_id,
                    customer_name=(customer_name or "").strip() or None,
                    mode="bot",
                    last_message_at=now,
                )
                session.add(conv)
                await session.flush()
            else:
                conv.last_message_at = now
                if customer_name and not conv.customer_name:
                    conv.customer_name = customer_name.strip()
            conv_id = conv.id

        vs = VoiceSession(
            tenant_id=tenant_id,
            channel_id=channel_id,
            conversation_id=conv_id,
            source=source,
            status="active",
            provider=provider,
            model=model,
            voice_name=voice_name,
            external_caller_id=external_user_id,
            started_at=now,
        )
        session.add(vs)
        await session.flush()

        instruction = build_live_voice_system_instruction(
            shop_name=shop_name,
            tone=tone,
            greeting=greeting,
            fallback_message=fallback,
            extra_instructions=extra,
            handoff_keywords=keywords,
        )
        return LiveVoiceBootstrap(
            tenant_id=tenant_id,
            voice_session_id=vs.id,
            conversation_id=conv_id,
            shop_name=shop_name,
            greeting=greeting,
            fallback_message=fallback,
            voice_name=voice_name,
            system_instruction=instruction,
        )
