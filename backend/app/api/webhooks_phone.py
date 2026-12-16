"""Twilio Voice webhook (TwiML) and bidirectional Media Streams WebSocket router."""

import contextlib
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request, Response, WebSocket, status
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.webhooks_phone_helpers import load_phone_channel, wait_for_twilio_start
from app.channels.factory import ChannelAdapterFactory
from app.channels.phone import (
    TwilioCallTransferClient,
    build_connect_stream_twiml,
    build_transfer_twiml,
    sign_phone_stream_token,
    verify_phone_stream_token,
    verify_twilio_signature,
)
from app.core.config import Settings
from app.core.logging import get_logger
from app.core.tenant_context import tenant_scoped_session
from app.rag.embeddings import Embedder, create_embedder
from app.services.phone_stream_bridge import run_twilio_media_stream_bridge
from app.services.quota import check_tenant_eligibility
from app.services.voice_sessions import LiveVoiceAccessError, bootstrap_live_voice_session
from app.voice.realtime import (
    LiveToolExecutor,
    RealtimeSessionConfig,
    RealtimeVoiceProvider,
    resolve_realtime_voice_provider,
)

logger = get_logger("app.api.webhooks_phone")


def create_phone_webhooks_router(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    adapter_factory: ChannelAdapterFactory,
    embedder: Embedder | None = None,
    voice_provider: RealtimeVoiceProvider | None = None,
) -> APIRouter:
    """Build Twilio Voice TwiML webhook and Media Stream WebSocket routes."""
    router = APIRouter(prefix="/webhooks/phone", tags=["webhooks-phone"])
    resolved_emb: Embedder | None = embedder
    resolved_provider: RealtimeVoiceProvider | None = voice_provider

    def _get_deps() -> tuple[Embedder, RealtimeVoiceProvider]:
        nonlocal resolved_emb, resolved_provider
        if resolved_emb is None:
            resolved_emb = create_embedder(settings)
        if resolved_provider is None:
            resolved_provider = resolve_realtime_voice_provider(settings)
        return resolved_emb, resolved_provider

    @router.post("/{channel_id}")
    async def receive_twilio_voice_webhook(
        channel_id: UUID,
        request: Request,
        x_twilio_signature: str | None = Header(default=None, alias="X-Twilio-Signature"),
    ) -> Response:
        tenant_id, auth_token, creds = await load_phone_channel(
            session_factory, channel_id=channel_id, settings=settings
        )
        form = await request.form()
        params = {str(k): str(v) for k, v in form.multi_items()}
        public_url = f"{settings.public_api_base_url.rstrip('/')}/webhooks/phone/{channel_id}"
        sig = x_twilio_signature or ""
        if not (
            verify_twilio_signature(public_url, params, sig, auth_token)
            or verify_twilio_signature(str(request.url), params, sig, auth_token)
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid X-Twilio-Signature"
            )

        call_sid = params.get("CallSid", "").strip() or "call-unknown"
        caller = params.get("From", "").strip() or "caller-unknown"
        handoff_num = creds.get("handoff_phone_number", "").strip() or None

        async with tenant_scoped_session(session_factory, tenant_id) as session:
            eligibility = await check_tenant_eligibility(session, tenant_id=tenant_id)
        if not eligibility.allowed:
            twiml = build_transfer_twiml(
                message_th="ขออภัยค่ะ ระบบตอบรับอัตโนมัติไม่พร้อมใช้งานในขณะนี้ กรุณาติดต่อเจ้าหน้าที่ค่ะ",
                handoff_phone_number=handoff_num,
            )
            return Response(content=twiml, media_type="application/xml; charset=utf-8")

        ws_base = (
            settings.public_api_base_url.rstrip("/")
            .replace("https://", "wss://")
            .replace("http://", "ws://")
        )
        stream_token = sign_phone_stream_token(
            tenant_id=tenant_id, channel_id=channel_id, call_sid=call_sid,
            caller_number=caller, settings=settings,
        )
        twiml = build_connect_stream_twiml(
            stream_ws_url=f"{ws_base}/webhooks/phone/{channel_id}/stream",
            stream_token=stream_token, caller_number=caller, call_sid=call_sid,
        )
        return Response(content=twiml, media_type="application/xml; charset=utf-8")

    @router.websocket("/{channel_id}/stream")
    async def twilio_media_stream(websocket: WebSocket, channel_id: UUID) -> None:
        await websocket.accept()
        try:
            stream_sid, call_sid, token = await wait_for_twilio_start(websocket)
            claims = verify_phone_stream_token(
                token, expected_channel_id=channel_id, settings=settings
            )
            tenant_id, auth_token, creds = await load_phone_channel(
                session_factory, channel_id=channel_id, settings=settings
            )
            if tenant_id != claims.tenant_id:
                raise ValueError("Tenant mismatch")
        except Exception as exc:
            logger.warning("phone_stream_auth_failed", channel_id=str(channel_id), error=str(exc))
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return

        emb, provider = _get_deps()
        try:
            boot = await bootstrap_live_voice_session(
                session_factory, tenant_id=tenant_id, source="phone",
                provider=provider.provider_name, model=provider.model_name,
                channel_id=channel_id, external_user_id=claims.caller_number or call_sid,
                customer_name=claims.caller_number or None, require_realtime_flag=False,
            )
        except LiveVoiceAccessError:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return

        account_sid = creds.get("twilio_account_sid", "").strip()
        handoff_num = creds.get("handoff_phone_number", "").strip()
        transfer_client = (
            TwilioCallTransferClient(account_sid=account_sid, auth_token=auth_token)
            if (account_sid and handoff_num)
            else None
        )

        async def _transfer(active_call_sid: str, fallback_msg: str) -> bool:
            if transfer_client is None or not handoff_num:
                return False
            return await transfer_client.transfer_call(
                active_call_sid, handoff_phone_number=handoff_num, message_th=fallback_msg
            )

        executor = LiveToolExecutor(
            session_factory=session_factory, embedder=emb, tenant_id=tenant_id,
            conversation_id=boot.conversation_id, fallback_message=boot.fallback_message,
            alert_factory=adapter_factory,
        )
        cfg = RealtimeSessionConfig(
            system_instruction=boot.system_instruction, voice_name=boot.voice_name,
            greeting=boot.greeting, model=provider.model_name,
        )
        try:
            async with provider.open_session(cfg) as live_session:
                await run_twilio_media_stream_bridge(
                    websocket, live_session, executor,
                    stream_sid=stream_sid, call_sid=call_sid or claims.call_sid,
                    session_factory=session_factory, tenant_id=tenant_id,
                    voice_session_id=boot.voice_session_id,
                    conversation_id=boot.conversation_id, model=provider.model_name,
                    max_session_seconds=settings.voice_live_max_session_seconds,
                    transfer_fn=_transfer if transfer_client else None,
                )
        finally:
            with contextlib.suppress(Exception):
                await websocket.close()

    return router
