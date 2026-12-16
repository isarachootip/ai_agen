"""Pluggable Speech-to-Text protocol and factory (Gemini, OpenAI, Mock)."""

from typing import Protocol, runtime_checkable

from app.core.config import Settings
from app.voice.stt_gemini import GeminiSTTClient
from app.voice.stt_mock import MockSTTClient
from app.voice.stt_openai import OpenAISTTClient
from app.voice.types import AudioClip, TranscriptionResult

__all__ = [
    "GeminiSTTClient",
    "MockSTTClient",
    "OpenAISTTClient",
    "SpeechToTextClient",
    "create_stt_client",
]


@runtime_checkable
class SpeechToTextClient(Protocol):
    """Async interface for transcribing inbound customer voice notes."""

    async def transcribe(
        self,
        audio: AudioClip,
        *,
        language_hint: str = "th",
    ) -> TranscriptionResult:
        """Transcribe raw audio bytes into text."""
        ...


def create_stt_client(settings: Settings) -> SpeechToTextClient:
    """Instantiate the configured STT provider (gemini, openai, or mock)."""
    if settings.stt_provider == "mock":
        return MockSTTClient()
    if settings.stt_provider == "openai":
        return OpenAISTTClient(
            api_key=settings.openai_api_key,
            model=settings.stt_model,
        )
    return GeminiSTTClient(
        api_key=settings.gemini_api_key,
        model=settings.stt_model,
        use_vertexai=settings.gemini_use_vertexai,
    )
