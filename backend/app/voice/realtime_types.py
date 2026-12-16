"""Typed events, configuration, and Protocols for Real-time Voicebot sessions."""

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

RealtimeEventType = Literal[
    "audio",
    "input_transcript",
    "output_transcript",
    "turn_complete",
    "interrupted",
    "tool_call",
    "error",
]

LIVE_INPUT_SAMPLE_RATE = 16_000
LIVE_OUTPUT_SAMPLE_RATE = 24_000


@dataclass(frozen=True)
class RealtimeToolCall:
    """Function tool invocation emitted by the live voice model."""

    call_id: str
    name: str
    args: dict[str, object]


@dataclass(frozen=True)
class RealtimeServerEvent:
    """Normalized server-side event streamed from a live voice session."""

    event_type: RealtimeEventType
    audio_pcm: bytes | None = None
    sample_rate: int = LIVE_OUTPUT_SAMPLE_RATE
    text: str | None = None
    tool_call: RealtimeToolCall | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class RealtimeSessionConfig:
    """Per-call voice model configuration constructed from tenant BotSetting."""

    system_instruction: str
    voice_name: str = "Kore"
    greeting: str = "สวัสดีค่ะ มีอะไรให้ช่วยดูแลสอบถามได้เลยนะคะ"
    model: str = "gemini-2.5-flash-native-audio-preview-12-2025"


@runtime_checkable
class RealtimeVoiceSession(Protocol):
    """Full-duplex real-time voice session abstraction (Gemini Live / Mock)."""

    async def send_audio_pcm(self, pcm16_16k: bytes) -> None:
        """Stream a chunk of 16kHz 16-bit mono PCM audio from the caller."""
        ...

    async def end_audio_turn(self) -> None:
        """Signal end of caller audio activity / push-to-talk release."""
        ...

    async def send_text(self, text: str) -> None:
        """Send an explicit text utterance into the live voice session."""
        ...

    async def send_tool_result(
        self,
        call_id: str,
        name: str,
        result: dict[str, object],
    ) -> None:
        """Return grounded tool execution results to the live voice model."""
        ...

    def events(self) -> AsyncIterator[RealtimeServerEvent]:
        """Yield normalized audio, transcript, barge-in, and tool-call events."""
        ...

    async def close(self) -> None:
        """Close the live voice session cleanly."""
        ...


@runtime_checkable
class RealtimeVoiceProvider(Protocol):
    """Factory opening full-duplex real-time voice sessions."""

    @property
    def provider_name(self) -> str: ...

    @property
    def model_name(self) -> str: ...

    def open_session(
        self,
        config: RealtimeSessionConfig,
    ) -> AbstractAsyncContextManager[RealtimeVoiceSession]:
        """Open a live voice session context manager."""
        ...
