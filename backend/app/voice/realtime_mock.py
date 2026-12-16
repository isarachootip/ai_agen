"""Deterministic offline Mock Real-time Voicebot provider for dev and tests."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import uuid4

from app.voice.realtime_tools import TOOL_HANDOFF_HUMAN, TOOL_SEARCH_KB
from app.voice.realtime_types import (
    LIVE_OUTPUT_SAMPLE_RATE,
    RealtimeServerEvent,
    RealtimeSessionConfig,
    RealtimeToolCall,
    RealtimeVoiceSession,
)

_HANDOFF_HINTS: tuple[str, ...] = ("แอดมิน", "คุยกับคน", "เจ้าหน้าที่", "admin")


class MockRealtimeVoiceSession:
    """Offline full-duplex voice session exercising RAG/handoff tools and PCM streaming."""

    def __init__(self, config: RealtimeSessionConfig) -> None:
        self._config = config
        self._queue: asyncio.Queue[RealtimeServerEvent | None] = asyncio.Queue()
        self._audio_buf = bytearray()
        self._closed = False

    async def send_audio_pcm(self, pcm16_16k: bytes) -> None:
        if self._closed or not pcm16_16k:
            return
        self._audio_buf.extend(pcm16_16k)

    async def end_audio_turn(self) -> None:
        if self._closed or not self._audio_buf:
            return
        raw = bytes(self._audio_buf)
        self._audio_buf.clear()
        if raw.startswith(b"TEXT:"):
            utterance = raw[5:].decode("utf-8", errors="ignore").strip()
        else:
            utterance = "ค่าจัดส่งกี่บาทคะ"
        await self._handle_utterance(utterance)

    async def send_text(self, text: str) -> None:
        if self._closed:
            return
        cleaned = text.strip()
        if cleaned:
            await self._handle_utterance(cleaned)

    async def _handle_utterance(self, utterance: str) -> None:
        await self._queue.put(RealtimeServerEvent(event_type="input_transcript", text=utterance))
        call_id = f"mock-call-{uuid4().hex[:8]}"
        lower = utterance.lower()
        if any(hint in lower for hint in _HANDOFF_HINTS):
            await self._queue.put(
                RealtimeServerEvent(
                    event_type="tool_call",
                    tool_call=RealtimeToolCall(
                        call_id=call_id,
                        name=TOOL_HANDOFF_HUMAN,
                        args={"reason": "customer_requested_admin", "customer_question": utterance},
                    ),
                )
            )
            return

        await self._queue.put(
            RealtimeServerEvent(
                event_type="tool_call",
                tool_call=RealtimeToolCall(
                    call_id=call_id,
                    name=TOOL_SEARCH_KB,
                    args={"query": utterance},
                ),
            )
        )

    async def send_tool_result(
        self, call_id: str, name: str, result: dict[str, object]
    ) -> None:
        del call_id
        if self._closed:
            return
        if name == TOOL_HANDOFF_HUMAN:
            reply = str(
                result.get(
                    "fallback_message",
                    "ขออนุญาตส่งต่อให้แอดมินดูแลและติดต่อกลับนะคะ",
                )
            )
        else:
            passages = result.get("passages")
            if isinstance(passages, list) and passages and isinstance(passages[0], dict):
                snippet = str(passages[0].get("content", "")).strip()[:220]
                reply = f"จากข้อมูลร้านนะคะ {snippet}"
            else:
                reply = "ขออภัยค่ะ ข้อมูลส่วนนี้ขออนุญาตให้แอดมินตรวจสอบและติดต่อกลับนะคะ"

        await self._queue.put(RealtimeServerEvent(event_type="output_transcript", text=reply))
        # Emit 0.25s of 24kHz 16-bit mono PCM audio so browser playback queue is exercised
        pcm_chunk = b"\x00\x00" * (LIVE_OUTPUT_SAMPLE_RATE // 4)
        await self._queue.put(
            RealtimeServerEvent(
                event_type="audio",
                audio_pcm=pcm_chunk,
                sample_rate=LIVE_OUTPUT_SAMPLE_RATE,
            )
        )
        await self._queue.put(RealtimeServerEvent(event_type="turn_complete"))

    async def events(self) -> AsyncIterator[RealtimeServerEvent]:
        while True:
            item = await self._queue.get()
            if item is None:
                break
            yield item

    async def close(self) -> None:
        if not self._closed:
            self._closed = True
            await self._queue.put(None)


class MockRealtimeVoiceProvider:
    """Opens deterministic MockRealtimeVoiceSession instances offline."""

    @property
    def provider_name(self) -> str:
        return "mock"

    @property
    def model_name(self) -> str:
        return "mock-live-voice"

    @asynccontextmanager
    async def open_session(
        self, config: RealtimeSessionConfig
    ) -> AsyncIterator[RealtimeVoiceSession]:
        session = MockRealtimeVoiceSession(config)
        try:
            yield session
        finally:
            await session.close()
