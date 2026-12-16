"""OpenAI Text-to-Speech client (gpt-4o-mini-tts / tts-1)."""

from typing import Literal, Protocol

from openai import AsyncOpenAI

from app.voice.types import SynthesizedAudio, VoiceError, estimate_speech_duration_ms

OpenAIResponseFormat = Literal["mp3", "aac", "wav"]
_OPENAI_VOICES = frozenset(
    {"alloy", "ash", "coral", "echo", "fable", "nova", "onyx", "sage", "shimmer"}
)


class _OpenAISpeechResponseLike(Protocol):
    content: bytes


class _OpenAISpeechLike(Protocol):
    async def create(
        self,
        *,
        model: str,
        voice: str,
        input: str,
        response_format: str,
    ) -> _OpenAISpeechResponseLike: ...


class _OpenAIAudioLike(Protocol):
    @property
    def speech(self) -> _OpenAISpeechLike: ...


class _OpenAIClientLike(Protocol):
    @property
    def audio(self) -> _OpenAIAudioLike: ...


class OpenAITTSClient:
    """Async Text-to-Speech client calling OpenAI Audio Speech API."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gpt-4o-mini-tts",
        response_format: OpenAIResponseFormat = "aac",
        client: _OpenAIClientLike | None = None,
    ) -> None:
        if not api_key and client is None:
            raise ValueError("OPENAI_API_KEY is required when TTS_PROVIDER=openai")
        self._model = model
        self._format: OpenAIResponseFormat = response_format
        self._client: _OpenAIClientLike = (
            client if client is not None else AsyncOpenAI(api_key=api_key)  # type: ignore[assignment]
        )

    async def synthesize(
        self,
        text: str,
        *,
        voice_name: str = "nova",
    ) -> SynthesizedAudio:
        """Synthesize text via OpenAI Audio Speech API."""
        cleaned = text.strip()
        if not cleaned:
            raise VoiceError("Cannot synthesize empty text")
        resolved_voice = voice_name.lower() if voice_name.lower() in _OPENAI_VOICES else "nova"
        try:
            response = await self._client.audio.speech.create(
                model=self._model,
                voice=resolved_voice,
                input=cleaned,
                response_format=self._format,
            )
        except Exception as exc:
            raise VoiceError(f"OpenAI TTS failed: {exc}") from exc

        data = bytes(response.content)
        if not data:
            raise VoiceError("OpenAI TTS returned empty audio bytes")

        mime_map = {"mp3": "audio/mpeg", "aac": "audio/mp4", "wav": "audio/wav"}
        ext_map = {"mp3": "mp3", "aac": "m4a", "wav": "wav"}
        return SynthesizedAudio(
            data=data,
            mime_type=mime_map[self._format],
            file_ext=ext_map[self._format],
            duration_ms=estimate_speech_duration_ms(cleaned),
            provider="openai",
            model=self._model,
        )
