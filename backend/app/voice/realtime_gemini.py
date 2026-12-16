"""Google Gemini Live API real-time bidirectional voice provider (google-genai)."""

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Protocol

from google import genai
from google.genai import types as genai_types

from app.rag.embeddings_gemini import resolve_vertexai_flag
from app.voice.realtime_gemini_tools import build_gemini_live_tools
from app.voice.realtime_types import (
    LIVE_OUTPUT_SAMPLE_RATE,
    RealtimeServerEvent,
    RealtimeSessionConfig,
    RealtimeToolCall,
    RealtimeVoiceSession,
)


class _RawLiveSessionLike(Protocol):
    async def send_realtime_input(self, **kwargs: object) -> None: ...
    async def send_client_content(self, **kwargs: object) -> None: ...
    async def send_tool_response(self, **kwargs: object) -> None: ...
    def receive(self) -> AsyncIterator[object]: ...
    async def close(self) -> None: ...


class _AsyncLiveConnectorLike(Protocol):
    def connect(
        self, *, model: str, config: object
    ) -> AbstractAsyncContextManager[_RawLiveSessionLike]: ...


class _GenAIAioLike(Protocol):
    @property
    def live(self) -> _AsyncLiveConnectorLike: ...


class _GenAILiveClientLike(Protocol):
    @property
    def aio(self) -> _GenAIAioLike: ...


class GeminiLiveVoiceSession:
    """Adapter translating google-genai AsyncSession messages to RealtimeServerEvents."""

    def __init__(self, raw_session: _RawLiveSessionLike) -> None:
        self._raw = raw_session

    async def send_audio_pcm(self, pcm16_16k: bytes) -> None:
        if not pcm16_16k:
            return
        await self._raw.send_realtime_input(
            audio=genai_types.Blob(data=pcm16_16k, mime_type="audio/pcm;rate=16000")
        )

    async def end_audio_turn(self) -> None:
        await self._raw.send_realtime_input(audio_stream_end=True)

    async def send_text(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned:
            return
        turn = genai_types.Content(role="user", parts=[genai_types.Part.from_text(text=cleaned)])
        await self._raw.send_client_content(turns=turn, turn_complete=True)

    async def send_tool_result(
        self, call_id: str, name: str, result: dict[str, object]
    ) -> None:
        fn_resp = genai_types.FunctionResponse(id=call_id, name=name, response=result)
        await self._raw.send_tool_response(function_responses=[fn_resp])

    async def events(self) -> AsyncIterator[RealtimeServerEvent]:
        async for message in self._raw.receive():
            for ev in _translate_gemini_live_message(message):
                yield ev

    async def close(self) -> None:
        await self._raw.close()


def _translate_gemini_live_message(message: object) -> list[RealtimeServerEvent]:
    out: list[RealtimeServerEvent] = []
    server_content = getattr(message, "server_content", None)
    if server_content is not None:
        if getattr(server_content, "interrupted", False):
            out.append(RealtimeServerEvent(event_type="interrupted"))

        in_tx = getattr(server_content, "input_transcription", None)
        in_text = str(getattr(in_tx, "text", "") or "").strip() if in_tx else ""
        if in_text:
            out.append(RealtimeServerEvent(event_type="input_transcript", text=in_text))

        out_tx = getattr(server_content, "output_transcription", None)
        out_text = str(getattr(out_tx, "text", "") or "").strip() if out_tx else ""
        if out_text:
            out.append(RealtimeServerEvent(event_type="output_transcript", text=out_text))

        model_turn = getattr(server_content, "model_turn", None)
        parts = getattr(model_turn, "parts", None) or [] if model_turn else []
        for part in parts:
            inline = getattr(part, "inline_data", None)
            data = getattr(inline, "data", None) if inline else None
            if isinstance(data, (bytes, bytearray)) and len(data) > 0:
                out.append(
                    RealtimeServerEvent(
                        event_type="audio",
                        audio_pcm=bytes(data),
                        sample_rate=LIVE_OUTPUT_SAMPLE_RATE,
                    )
                )

        if getattr(server_content, "turn_complete", False):
            out.append(RealtimeServerEvent(event_type="turn_complete"))

    tool_call = getattr(message, "tool_call", None)
    fn_calls = getattr(tool_call, "function_calls", None) or [] if tool_call else []
    for fc in fn_calls:
        call_id = str(getattr(fc, "id", "") or "call-1")
        name = str(getattr(fc, "name", "") or "")
        raw_args = getattr(fc, "args", None)
        args = dict(raw_args) if isinstance(raw_args, dict) else {}
        if name:
            out.append(
                RealtimeServerEvent(
                    event_type="tool_call",
                    tool_call=RealtimeToolCall(call_id=call_id, name=name, args=args),
                )
            )
    return out


class GeminiLiveVoiceProvider:
    """Opens authenticated Gemini Live API sessions with Thai voice & RAG tools."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-2.5-flash-native-audio-preview-12-2025",
        use_vertexai: bool | None = None,
        client: _GenAILiveClientLike | None = None,
    ) -> None:
        if not api_key and client is None:
            raise ValueError("GEMINI_API_KEY is required when VOICE_LIVE_PROVIDER=gemini")
        self._model = model
        self._vertexai = resolve_vertexai_flag(api_key, use_vertexai)
        self._client: _GenAILiveClientLike = (
            client
            if client is not None
            else genai.Client(  # type: ignore[assignment]
                api_key=api_key,
                vertexai=self._vertexai,
            )
        )

    @property
    def provider_name(self) -> str:
        return "gemini"

    @property
    def model_name(self) -> str:
        return self._model

    @asynccontextmanager
    async def open_session(
        self, config: RealtimeSessionConfig
    ) -> AsyncIterator[RealtimeVoiceSession]:
        live_cfg = genai_types.LiveConnectConfig(
            response_modalities=[genai_types.Modality.AUDIO],
            system_instruction=config.system_instruction,
            speech_config=genai_types.SpeechConfig(
                voice_config=genai_types.VoiceConfig(
                    prebuilt_voice_config=genai_types.PrebuiltVoiceConfig(
                        voice_name=config.voice_name or "Kore"
                    )
                )
            ),
            tools=build_gemini_live_tools(),
            input_audio_transcription=genai_types.AudioTranscriptionConfig(),
            output_audio_transcription=genai_types.AudioTranscriptionConfig(),
        )
        async with self._client.aio.live.connect(
            model=config.model or self._model,
            config=live_cfg,
        ) as raw_session:
            yield GeminiLiveVoiceSession(raw_session)
