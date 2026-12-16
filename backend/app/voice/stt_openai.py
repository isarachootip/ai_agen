"""OpenAI Speech-to-Text client (gpt-4o-mini-transcribe / whisper-1)."""

from typing import Protocol

from openai import AsyncOpenAI

from app.voice.types import AudioClip, TranscriptionResult, VoiceError

_MIME_TO_EXT: dict[str, str] = {
    "audio/mp4": "m4a",
    "audio/m4a": "m4a",
    "audio/x-m4a": "m4a",
    "audio/aac": "aac",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/ogg": "ogg",
    "audio/webm": "webm",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
}


class _OpenAITranscriptionsLike(Protocol):
    async def create(
        self,
        *,
        model: str,
        file: tuple[str, bytes, str],
        language: str,
    ) -> object: ...


class _OpenAIAudioLike(Protocol):
    @property
    def transcriptions(self) -> _OpenAITranscriptionsLike: ...


class _OpenAIClientLike(Protocol):
    @property
    def audio(self) -> _OpenAIAudioLike: ...


class OpenAISTTClient:
    """Async Speech-to-Text client calling OpenAI Audio Transcriptions API."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gpt-4o-mini-transcribe",
        client: _OpenAIClientLike | None = None,
    ) -> None:
        if not api_key and client is None:
            raise ValueError("OPENAI_API_KEY is required when STT_PROVIDER=openai")
        self._model = model
        self._client: _OpenAIClientLike = (
            client if client is not None else AsyncOpenAI(api_key=api_key)
        )

    async def transcribe(
        self,
        audio: AudioClip,
        *,
        language_hint: str = "th",
    ) -> TranscriptionResult:
        """Transcribe inbound audio clip via OpenAI Transcriptions endpoint."""
        if not audio.data:
            raise VoiceError("Audio payload is empty")
        ext = _MIME_TO_EXT.get(audio.mime_type.split(";")[0].strip().lower(), "m4a")
        try:
            response = await self._client.audio.transcriptions.create(
                model=self._model,
                file=(f"voice.{ext}", audio.data, audio.mime_type),
                language=language_hint,
            )
        except Exception as exc:
            raise VoiceError(f"OpenAI STT failed: {exc}") from exc

        text = str(getattr(response, "text", "") or "").strip()
        return TranscriptionResult(
            text=text,
            language=language_hint,
            duration_ms=audio.duration_ms,
            provider="openai",
            model=self._model,
        )
