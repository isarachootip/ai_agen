"""Multi-channel creation (Fernet-encrypted), listing, deletion, and connection testing."""

import secrets
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.crypto import decrypt_credentials, encrypt_credentials
from app.core.plans import get_plan_config
from app.core.tenant_context import tenant_scoped_session
from app.models.messaging import Channel
from app.models.tenant import Tenant
from app.schemas.channels import (
    ChannelResponse,
    ChannelTestResponse,
    ChannelType,
    CreateChannelRequest,
)
from app.services.channel_tester import ChannelTester, HttpxChannelTester

__all__ = [
    "ChannelLimitExceededError",
    "ChannelNotFoundError",
    "ChannelTester",
    "HttpxChannelTester",
    "create_channel",
    "delete_channel",
    "list_channels",
    "test_channel_connection",
]


class ChannelNotFoundError(LookupError):
    """Raised when a channel does not exist within the caller's tenant."""


class ChannelLimitExceededError(ValueError):
    """Raised when the tenant reaches their subscription plan's max_channels."""


def _to_response(settings: Settings, channel: Channel) -> ChannelResponse:
    base = settings.public_api_base_url.rstrip("/")
    ch_type: ChannelType = channel.type  # type: ignore[assignment]
    webhook_url = (
        f"{base}/widget/{channel.id}/messages"
        if ch_type == "web"
        else f"{base}/webhooks/{ch_type}/{channel.id}"
    )
    embed = (
        f'<script src="{base}/widget/{channel.id}/embed.js" async></script>'
        if ch_type == "web"
        else None
    )
    return ChannelResponse(
        id=channel.id, type=ch_type, name=channel.name, active=channel.active,
        webhook_url=webhook_url, embed_snippet=embed, created_at=channel.created_at,
    )


def _build_credentials_and_secret(payload: CreateChannelRequest) -> tuple[dict[str, str], str]:
    if payload.type == "line":
        token = (payload.channel_access_token or "").strip()
        secret = (payload.webhook_secret or "").strip()
        if len(token) < 10:
            raise ValueError("LINE channel_access_token is required")
        if len(secret) < 6:
            raise ValueError("LINE webhook_secret (Channel Secret) is required")
        return {"channel_access_token": token}, secret

    if payload.type in {"facebook", "instagram"}:
        token = (payload.page_access_token or payload.channel_access_token or "").strip()
        secret = (payload.webhook_secret or "").strip()
        if len(token) < 10:
            raise ValueError(f"{payload.type} page_access_token is required")
        if len(secret) < 6:
            raise ValueError(f"{payload.type} webhook_secret (Meta App Secret) is required")
        verify_token = (payload.verify_token or "").strip() or secret
        return {"page_access_token": token, "verify_token": verify_token}, secret

    if payload.type == "phone":
        phone_num = (payload.phone_number or "").strip()
        auth_token = (payload.webhook_secret or "").strip()
        if not phone_num:
            raise ValueError("phone_number (E.164, e.g. +6621234567) is required")
        if len(auth_token) < 6:
            raise ValueError("webhook_secret (Twilio Auth Token) is required")
        return {
            "phone_number": phone_num,
            "twilio_account_sid": (payload.twilio_account_sid or "").strip(),
            "handoff_phone_number": (payload.handoff_phone_number or "").strip(),
        }, auth_token

    origins = ",".join(o.strip().rstrip("/") for o in payload.allowed_origins if o.strip())
    accent = payload.accent_color.strip() or "#0f766e"
    secret = (payload.webhook_secret or "").strip() or secrets.token_urlsafe(24)
    return {"allowed_origins": origins, "accent_color": accent}, secret


async def create_channel(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    tenant_id: UUID,
    payload: CreateChannelRequest,
) -> ChannelResponse:
    """Encrypt credentials with Fernet, enforce plan max_channels, and save channel."""
    cleaned_name = payload.name.strip()
    if not cleaned_name:
        raise ValueError("Channel name must not be blank")
    if not settings.fernet_key:
        raise RuntimeError("FERNET_KEY is not configured on the server")

    creds_dict, webhook_secret = _build_credentials_and_secret(payload)
    encrypted = encrypt_credentials(creds_dict, fernet_key=settings.fernet_key)

    async with tenant_scoped_session(session_factory, tenant_id) as session:
        tenant = (await session.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one()
        plan = get_plan_config(tenant.plan)
        cnt_q = select(func.count(Channel.id)).where(
            Channel.tenant_id == tenant_id, Channel.active.is_(True)
        )
        if int((await session.execute(cnt_q)).scalar_one()) >= plan.max_channels:
            raise ChannelLimitExceededError(
                f"Channel limit reached ({plan.max_channels} for plan '{plan.name}')"
            )
        channel = Channel(
            id=uuid4(), tenant_id=tenant_id, type=payload.type, name=cleaned_name,
            credentials_encrypted=encrypted, webhook_secret=webhook_secret, active=True,
        )
        session.add(channel)
        await session.flush()
        return _to_response(settings, channel)


async def list_channels(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    tenant_id: UUID,
) -> list[ChannelResponse]:
    """List all tenant channels newest-first without exposing encrypted secrets."""
    async with tenant_scoped_session(session_factory, tenant_id) as session:
        rows = (
            await session.execute(
                select(Channel)
                .where(Channel.tenant_id == tenant_id)
                .order_by(Channel.created_at.desc())
            )
        ).scalars().all()
    return [_to_response(settings, row) for row in rows]


async def delete_channel(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    tenant_id: UUID,
    channel_id: UUID,
) -> None:
    """Remove a channel owned by the tenant under FORCE RLS."""
    async with tenant_scoped_session(session_factory, tenant_id) as session:
        channel = (
            await session.execute(
                select(Channel).where(Channel.id == channel_id, Channel.tenant_id == tenant_id)
            )
        ).scalar_one_or_none()
        if channel is None:
            raise ChannelNotFoundError(f"Channel {channel_id} not found")
        await session.delete(channel)


async def test_channel_connection(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    tester: ChannelTester,
    *,
    tenant_id: UUID,
    channel_id: UUID,
) -> ChannelTestResponse:
    """Decrypt channel credentials and probe the platform API or widget config."""
    async with tenant_scoped_session(session_factory, tenant_id) as session:
        channel = (
            await session.execute(
                select(Channel).where(Channel.id == channel_id, Channel.tenant_id == tenant_id)
            )
        ).scalar_one_or_none()
        if channel is None:
            raise ChannelNotFoundError(f"Channel {channel_id} not found")
        ch_type, ch_name = channel.type, channel.name
        creds = decrypt_credentials(channel.credentials_encrypted, fernet_key=settings.fernet_key)
    if ch_type == "line":
        token = creds.get("channel_access_token", "").strip()
        if not token:
            return ChannelTestResponse(ok=False, error="Missing channel_access_token")
        return await tester.test_line_token(token)
    if ch_type in {"facebook", "instagram"}:
        tok = (creds.get("page_access_token", "") or creds.get("channel_access_token", "")).strip()
        if not tok:
            return ChannelTestResponse(ok=False, error="Missing page_access_token")
        return await tester.test_meta_token(tok, platform=ch_type)
    if ch_type == "phone":
        basic = creds.get("phone_number", "").strip() or str(channel_id)
        return ChannelTestResponse(ok=True, bot_name=ch_name, basic_id=basic)
    return ChannelTestResponse(ok=True, bot_name=ch_name, basic_id=str(channel_id))
