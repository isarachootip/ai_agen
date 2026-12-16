"""Full-duplex WebSocket bridge connecting browser audio clients to RealtimeVoiceSession."""

import asyncio
import base64
import contextlib
import time
from uuid import UUID

from fastapi import WebSocket, WebSocketDisconnect
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.logging import get_logger
from app.schemas.voice import VoiceSessionStatus
from app.services.voice_sessions import finish_voice_session, persist_live_turn
from app.voice.realtime_tools import LiveToolExecutor
from app.voice.realtime_types import LIVE_OUTPUT_SAMPLE_RATE, RealtimeVoiceSession

logger = get_logger("app.services.voice_live_bridge")


class _TurnAccumulator:
    """Mutable per-session state accumulating customer/bot captions between turn_complete events."""

    def __init__(self) -> None:
        self.customer_parts: list[str] = []
        self.bot_parts: list[str] = []
        self.handoff_triggered: bool = False

    def flush(self) -> tuple[str, str]:
        cust = " ".join(p for p in self.customer_parts if p).strip()
        bot = " ".join(p for p in self.bot_parts if p).strip()
        self.customer_parts.clear()
        self.bot_parts.clear()
        return cust, bot


async def _pump_client_to_model(
    websocket: WebSocket,
    live_session: RealtimeVoiceSession,
) -> None:
    while True:
        payload = await websocket.receive_json()
        if not isinstance(payload, dict):
            continue
        msg_type = str(payload.get("type", "")).strip()
        if msg_type == "audio":
            raw_b64 = payload.get("data")
            if isinstance(raw_b64, str) and raw_b64:
                try:
                    pcm = base64.b64decode(raw_b64)
                except Exception:
                    continue
                await live_session.send_audio_pcm(pcm)
        elif msg_type == "audio_end":
            await live_session.end_audio_turn()
        elif msg_type == "text":
            text = str(payload.get("text", "")).strip()
            if text:
                await live_session.send_text(text)
        elif msg_type == "ping":
            await websocket.send_json({"type": "pong"})
        elif msg_type == "close":
            break


async def _pump_model_to_client(
    websocket: WebSocket,
    live_session: RealtimeVoiceSession,
    tool_executor: LiveToolExecutor,
    state: _TurnAccumulator,
    *,
    session_factory: async_sessionmaker[AsyncSession] | None,
    tenant_id: UUID,
    voice_session_id: UUID | None,
    conversation_id: UUID | None,
    model: str,
) -> None:
    async for ev in live_session.events():
        if ev.event_type == "audio" and ev.audio_pcm:
            await websocket.send_json(
                {
                    "type": "audio",
                    "data": base64.b64encode(ev.audio_pcm).decode("ascii"),
                    "sample_rate": ev.sample_rate or LIVE_OUTPUT_SAMPLE_RATE,
                }
            )
        elif ev.event_type == "input_transcript" and ev.text:
            state.customer_parts.append(ev.text)
            await websocket.send_json(
                {"type": "transcript", "role": "customer", "text": ev.text, "final": False}
            )
        elif ev.event_type == "output_transcript" and ev.text:
            state.bot_parts.append(ev.text)
            await websocket.send_json(
                {"type": "transcript", "role": "bot", "text": ev.text, "final": False}
            )
        elif ev.event_type == "interrupted":
            await websocket.send_json({"type": "interrupted"})
        elif ev.event_type == "tool_call" and ev.tool_call is not None:
            call = ev.tool_call
            await websocket.send_json(
                {"type": "tool_status", "tool": call.name, "status": "searching"}
            )
            result, triggered_handoff = await tool_executor.execute(call)
            if triggered_handoff:
                state.handoff_triggered = True
                await websocket.send_json(
                    {
                        "type": "handoff",
                        "reason": str(call.args.get("reason", "handoff")),
                        "message": str(result.get("fallback_message", "")),
                    }
                )
            await live_session.send_tool_result(call.call_id, call.name, result)
            await websocket.send_json(
                {"type": "tool_status", "tool": call.name, "status": "done"}
            )
        elif ev.event_type == "turn_complete":
            cust_text, bot_text = state.flush()
            if cust_text:
                await websocket.send_json(
                    {"type": "transcript", "role": "customer", "text": cust_text, "final": True}
                )
            if bot_text:
                await websocket.send_json(
                    {"type": "transcript", "role": "bot", "text": bot_text, "final": True}
                )
            if (
                session_factory is not None
                and voice_session_id is not None
                and (cust_text or bot_text)
            ):
                await persist_live_turn(
                    session_factory, tenant_id=tenant_id, voice_session_id=voice_session_id,
                    conversation_id=conversation_id, customer_text=cust_text,
                    bot_text=bot_text, model=model,
                )
        elif ev.event_type == "error":
            msg = ev.error_message or "Voice error"
            await websocket.send_json({"type": "error", "code": "model_error", "message": msg})


async def run_websocket_voice_bridge(
    websocket: WebSocket,
    live_session: RealtimeVoiceSession,
    tool_executor: LiveToolExecutor,
    *,
    session_factory: async_sessionmaker[AsyncSession] | None,
    tenant_id: UUID,
    voice_session_id: UUID | None,
    conversation_id: UUID | None,
    model: str,
    max_session_seconds: int = 300,
) -> VoiceSessionStatus:
    """Run bidirectional WebSocket <-> Live Voice loop with hard timeout and clean teardown."""
    started = time.monotonic()
    state = _TurnAccumulator()
    final_status: VoiceSessionStatus = "ended"

    c2m = asyncio.create_task(_pump_client_to_model(websocket, live_session))
    m2c = asyncio.create_task(
        _pump_model_to_client(
            websocket, live_session, tool_executor, state,
            session_factory=session_factory, tenant_id=tenant_id,
            voice_session_id=voice_session_id, conversation_id=conversation_id, model=model,
        )
    )
    try:
        done, pending = await asyncio.wait(
            {c2m, m2c},
            timeout=float(max_session_seconds),
            return_when=asyncio.FIRST_COMPLETED,
        )
        if not done:
            with contextlib.suppress(Exception):
                await websocket.send_json(
                    {
                        "type": "error",
                        "code": "session_timeout",
                        "message": "หมดเวลาการสนทนาต่อสายแล้ว กรุณากดโทรใหม่อีกครั้งค่ะ",
                    }
                )
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            exc = task.exception()
            if exc is not None and not isinstance(exc, WebSocketDisconnect):
                logger.warning("live_voice_bridge_error", tenant_id=str(tenant_id), error=str(exc))
                final_status = "failed"
    finally:
        await live_session.close()
        if state.handoff_triggered and final_status != "failed":
            final_status = "handoff"
        elapsed = int(time.monotonic() - started)
        if session_factory is not None and voice_session_id is not None:
            await finish_voice_session(
                session_factory,
                tenant_id=tenant_id,
                voice_session_id=voice_session_id,
                status=final_status,
                duration_seconds=elapsed,
                handoff_triggered=state.handoff_triggered,
            )
    return final_status
