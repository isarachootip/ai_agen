"""Bidirectional Twilio Voice Media Streams bridge to RealtimeVoiceSession."""

import asyncio
import base64
import contextlib
import time
from collections.abc import Awaitable, Callable
from uuid import UUID

from fastapi import WebSocket, WebSocketDisconnect
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import get_logger
from app.schemas.voice import VoiceSessionStatus
from app.services.voice_sessions import finish_voice_session, persist_live_turn
from app.voice.realtime_tools import LiveToolExecutor
from app.voice.realtime_types import RealtimeVoiceSession
from app.voice.telephony_codec import mulaw_8k_to_pcm16_16k, pcm16_24k_to_mulaw_8k

logger = get_logger("app.services.phone_stream_bridge")

PhoneTransferCallback = Callable[[str, str], Awaitable[bool]]


class _PhoneTurnState:
    def __init__(self) -> None:
        self.customer_parts: list[str] = []
        self.bot_parts: list[str] = []
        self.handoff_triggered: bool = False
        self.transfer_executed: bool = False

    def flush(self) -> tuple[str, str]:
        cust = " ".join(p for p in self.customer_parts if p).strip()
        bot = " ".join(p for p in self.bot_parts if p).strip()
        self.customer_parts.clear()
        self.bot_parts.clear()
        return cust, bot


async def _pump_twilio_to_model(
    websocket: WebSocket,
    live_session: RealtimeVoiceSession,
) -> None:
    while True:
        payload = await websocket.receive_json()
        if not isinstance(payload, dict):
            continue
        event = str(payload.get("event", "")).strip()
        if event == "media":
            media = payload.get("media")
            b64 = media.get("payload") if isinstance(media, dict) else None
            if isinstance(b64, str) and b64:
                try:
                    ulaw = base64.b64decode(b64)
                except Exception:
                    continue
                pcm16k = mulaw_8k_to_pcm16_16k(ulaw)
                if pcm16k:
                    await live_session.send_audio_pcm(pcm16k)
        elif event == "dtmf":
            dtmf = payload.get("dtmf")
            digit = str(dtmf.get("digit", "")) if isinstance(dtmf, dict) else ""
            if digit == "0":
                await live_session.send_text("ลูกค้ากด 0 ขอติดต่อเจ้าหน้าที่แอดมิน")
        elif event == "text":
            # Optional text frame for automated testing of phone streams
            text = str(payload.get("text", "")).strip()
            if text:
                await live_session.send_text(text)
        elif event == "audio_end":
            await live_session.end_audio_turn()
        elif event == "stop":
            break


async def _pump_model_to_twilio(
    websocket: WebSocket,
    live_session: RealtimeVoiceSession,
    tool_executor: LiveToolExecutor,
    state: _PhoneTurnState,
    *,
    stream_sid: str,
    call_sid: str,
    session_factory: async_sessionmaker[AsyncSession] | None,
    tenant_id: UUID,
    voice_session_id: UUID | None,
    conversation_id: UUID | None,
    model: str,
    transfer_fn: PhoneTransferCallback | None,
) -> None:
    async for ev in live_session.events():
        if ev.event_type == "audio" and ev.audio_pcm:
            ulaw = pcm16_24k_to_mulaw_8k(ev.audio_pcm)
            if ulaw:
                await websocket.send_json(
                    {
                        "event": "media",
                        "streamSid": stream_sid,
                        "media": {"payload": base64.b64encode(ulaw).decode("ascii")},
                    }
                )
        elif ev.event_type == "interrupted":
            await websocket.send_json({"event": "clear", "streamSid": stream_sid})
        elif ev.event_type == "input_transcript" and ev.text:
            state.customer_parts.append(ev.text)
        elif ev.event_type == "output_transcript" and ev.text:
            state.bot_parts.append(ev.text)
        elif ev.event_type == "tool_call" and ev.tool_call is not None:
            call = ev.tool_call
            result, triggered_handoff = await tool_executor.execute(call)
            await live_session.send_tool_result(call.call_id, call.name, result)
            if triggered_handoff:
                state.handoff_triggered = True
                if transfer_fn is not None and not state.transfer_executed:
                    fallback = str(
                        result.get("fallback_message", "ขออนุญาตโอนสายให้เจ้าหน้าที่ดูแลต่อนะคะ")
                    )
                    try:
                        state.transfer_executed = await transfer_fn(call_sid, fallback)
                    except Exception as exc:
                        logger.warning(
                            "phone_live_transfer_failed",
                            tenant_id=str(tenant_id),
                            call_sid=call_sid,
                            error=str(exc),
                        )
        elif ev.event_type == "turn_complete":
            cust_text, bot_text = state.flush()
            if (
                session_factory is not None
                and voice_session_id is not None
                and (cust_text or bot_text)
            ):
                await persist_live_turn(
                    session_factory,
                    tenant_id=tenant_id,
                    voice_session_id=voice_session_id,
                    conversation_id=conversation_id,
                    customer_text=cust_text,
                    bot_text=bot_text,
                    model=model,
                )


async def run_twilio_media_stream_bridge(
    websocket: WebSocket,
    live_session: RealtimeVoiceSession,
    tool_executor: LiveToolExecutor,
    *,
    stream_sid: str,
    call_sid: str,
    session_factory: async_sessionmaker[AsyncSession] | None,
    tenant_id: UUID,
    voice_session_id: UUID | None,
    conversation_id: UUID | None,
    model: str,
    max_session_seconds: int = 300,
    transfer_fn: PhoneTransferCallback | None = None,
) -> VoiceSessionStatus:
    """Run bidirectional Twilio Media Stream <-> RealtimeVoiceSession loop with timeout."""
    started = time.monotonic()
    state = _PhoneTurnState()
    final_status: VoiceSessionStatus = "ended"

    c2m = asyncio.create_task(_pump_twilio_to_model(websocket, live_session))
    m2c = asyncio.create_task(
        _pump_model_to_twilio(
            websocket, live_session, tool_executor, state,
            stream_sid=stream_sid, call_sid=call_sid, session_factory=session_factory,
            tenant_id=tenant_id, voice_session_id=voice_session_id,
            conversation_id=conversation_id, model=model, transfer_fn=transfer_fn,
        )
    )
    try:
        done, pending = await asyncio.wait(
            {c2m, m2c}, timeout=float(max_session_seconds), return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            exc = task.exception()
            if exc is not None and not isinstance(exc, WebSocketDisconnect):
                logger.warning("phone_bridge_error", tenant_id=str(tenant_id), error=str(exc))
                final_status = "failed"
    finally:
        with contextlib.suppress(Exception):
            await live_session.close()
        if state.handoff_triggered and final_status != "failed":
            final_status = "handoff"
        if session_factory is not None and voice_session_id is not None:
            await finish_voice_session(
                session_factory, tenant_id=tenant_id, voice_session_id=voice_session_id,
                status=final_status, duration_seconds=int(time.monotonic() - started),
                handoff_triggered=state.handoff_triggered,
            )
    return final_status
