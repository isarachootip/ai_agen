"""Pluggable Text-to-Speech protocol and factory (Gemini, OpenAI, Mock)."""

from typing import Protocol, runtime_checkable

from app.core.config import Settings
from app.voice.tts_gemini import GeminiTTSClient
from app.voice.tts_mock import MockTTSClient
from app.voice.tts_openai import OpenAITTSClient
from app.voice.types import SynthesizedAudio

__all__ = [
    "GeminiTTSClient",
    "MockTTSClient",
    "OpenAITTSClient",
    "TextToSpeechClient",
    "create_tts_client",
]


@runtime_checkable
class TextToSpeechClient(Protocol):
    """Async interface for synthesizing bot replies into playable voice notes."""

    async def synthesize(
        self,
        text: str,
        *,
        voice_name: str = "Kore",
    ) -> SynthesizedAudio:
        """Synthesize text into audio bytes and metadata."""
        ...


def create_tts_client(settings: Settings) -> TextToSpeechClient:
    """Instantiate the configured TTS provider (gemini, openai, or mock)."""
    if settings.tts_provider == "mock":
        return MockTTSClient()
    if settings.tts_provider == "openai":
        return OpenAITTSClient(
            api_key=settings.openai_api_key,
            model=settings.tts_model,
        )
    return GeminiTTSClient(
        api_key=settings.gemini_api_key,
        model=settings.tts_model,
        use_vertexai=settings.gemini_use_vertexai,
    )
