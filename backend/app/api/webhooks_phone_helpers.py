"""Helper functions for Twilio Voice webhook channel loading and stream handshake."""

import asyncio
from uuid import UUID

from fastapi import HTTPException, WebSocket, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.crypto import decrypt_credentials
from app.core.tenant_context import resolve_channel_tenant, tenant_scoped_session
from app.models.messaging import Channel


async def load_phone_channel(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    channel_id: UUID,
    settings: Settings,
) -> tuple[UUID, str, dict[str, str]]:
    """Resolve active phone channel under FORCE RLS and decrypt Twilio/SIP credentials."""
    async with session_factory() as lookup, lookup.begin():
        tenant_id = await resolve_channel_tenant(lookup, channel_id)
    if tenant_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Active phone channel not found"
        )
    async with tenant_scoped_session(session_factory, tenant_id) as session:
        ch = (
            await session.execute(
                select(Channel).where(
                    Channel.id == channel_id,
                    Channel.tenant_id == tenant_id,
                    Channel.type == "phone",
                    Channel.active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if ch is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Active phone channel not found"
            )
        creds = decrypt_credentials(ch.credentials_encrypted, fernet_key=settings.fernet_key)
        return tenant_id, ch.webhook_secret, creds


async def wait_for_twilio_start(websocket: WebSocket) -> tuple[str, str, str]:
    """Wait up to 10s for Twilio's `start` frame and return `(stream_sid, call_sid, token)`."""
    for _ in range(5):
        payload = await asyncio.wait_for(websocket.receive_json(), timeout=10.0)
        if not isinstance(payload, dict):
            continue
        if payload.get("event") == "start":
            start_obj = payload.get("start")
            if not isinstance(start_obj, dict):
                break
            stream_sid = str(start_obj.get("streamSid") or payload.get("streamSid") or "").strip()
            call_sid = str(start_obj.get("callSid", "")).strip()
            custom = start_obj.get("customParameters")
            token = str(custom.get("token", "")).strip() if isinstance(custom, dict) else ""
            if stream_sid and token:
                return stream_sid, call_sid, token
            break
    raise ValueError("Missing valid Twilio start frame")
