"""Deterministic mock Speech-to-Text client for offline tests and local dev."""

from app.voice.types import AudioClip, TranscriptionResult, VoiceError


class MockSTTClient:
    """Returns a predictable Thai transcript or UTF-8 text embedded in test bytes."""

    def __init__(self, *, fixed_transcript: str | None = None) -> None:
        self._fixed_transcript = fixed_transcript

    async def transcribe(
        self,
        audio: AudioClip,
        *,
        language_hint: str = "th",
    ) -> TranscriptionResult:
        """Return deterministic transcript for tests without calling external APIs."""
        if not audio.data:
            raise VoiceError("Audio payload is empty")
        if self._fixed_transcript is not None:
            transcript = self._fixed_transcript
        elif audio.data.startswith(b"TEXT:"):
            transcript = audio.data[5:].decode("utf-8", errors="ignore").strip()
        else:
            transcript = "ค่าจัดส่งกี่บาทคะ"
        return TranscriptionResult(
            text=transcript,
            language=language_hint,
            duration_ms=audio.duration_ms or 2000,
            provider="mock",
            model="mock-stt",
        )
