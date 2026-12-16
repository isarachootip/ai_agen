"""Google Gemini Text-to-Speech client via google-genai SDK."""

import asyncio
from typing import Protocol

from google import genai
from google.genai import types as genai_types

from app.rag.embeddings_gemini import resolve_vertexai_flag
from app.voice.types import (
    DEFAULT_PCM_SAMPLE_RATE,
    SynthesizedAudio,
    VoiceError,
    estimate_speech_duration_ms,
    pack_pcm16_to_wav,
)


class _GenAIModelsLike(Protocol):
    def generate_content(
        self,
        *,
        model: str,
        contents: object,
        config: object,
    ) -> object: ...


class _GenAIClientLike(Protocol):
    @property
    def models(self) -> _GenAIModelsLike: ...


def _parse_sample_rate(mime_type: str) -> int:
    for segment in mime_type.split(";"):
        piece = segment.strip().lower()
        if piece.startswith("rate="):
            try:
                parsed = int(piece[5:])
                if parsed > 0:
                    return parsed
            except ValueError:
                pass
    return DEFAULT_PCM_SAMPLE_RATE


def _extract_inline_audio(response: object) -> tuple[bytes, str]:
    candidates = getattr(response, "candidates", None) or []
    for candidate in candidates:
        content = getattr(candidate, "content", None)
        parts = getattr(content, "parts", None) or []
        for part in parts:
            inline = getattr(part, "inline_data", None)
            data = getattr(inline, "data", None)
            mime = str(getattr(inline, "mime_type", "") or "audio/L16;rate=24000")
            if isinstance(data, (bytes, bytearray)) and len(data) > 0:
                return bytes(data), mime
    raise VoiceError("Gemini TTS returned no inline audio bytes")


class GeminiTTSClient:
    """Text-to-speech client using Gemini native audio generation with WAV packaging."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-2.5-flash-preview-tts",
        use_vertexai: bool | None = None,
        client: _GenAIClientLike | None = None,
    ) -> None:
        if not api_key and client is None:
            raise ValueError("GEMINI_API_KEY is required when TTS_PROVIDER=gemini")
        self._model = model
        self._vertexai = resolve_vertexai_flag(api_key, use_vertexai)
        self._client: _GenAIClientLike = (
            client
            if client is not None
            else genai.Client(  # type: ignore[assignment]
                api_key=api_key,
                vertexai=self._vertexai,
            )
        )

    def _synthesize_sync(self, text: str, voice_name: str) -> SynthesizedAudio:
        cleaned = text.strip()
        if not cleaned:
            raise VoiceError("Cannot synthesize empty text")

        config = genai_types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=genai_types.SpeechConfig(
                voice_config=genai_types.VoiceConfig(
                    prebuilt_voice_config=genai_types.PrebuiltVoiceConfig(
                        voice_name=voice_name or "Kore",
                    )
                )
            ),
        )
        try:
            response = self._client.models.generate_content(
                model=self._model,
                contents=f"อ่านข้อความต่อไปนี้ด้วยน้ำเสียงสุภาพเป็นธรรมชาติ:\n{cleaned}",
                config=config,
            )
        except Exception as exc:
            raise VoiceError(f"Gemini TTS failed: {exc}") from exc

        raw_bytes, raw_mime = _extract_inline_audio(response)
        mime_lower = raw_mime.lower()
        if mime_lower.startswith(("audio/l16", "audio/pcm")) or not raw_bytes.startswith(
            (b"RIFF", b"ID3", b"\xff\xfb", b"OggS")
        ):
            sample_rate = _parse_sample_rate(raw_mime)
            wav_bytes, duration_ms = pack_pcm16_to_wav(raw_bytes, sample_rate=sample_rate)
            return SynthesizedAudio(
                data=wav_bytes,
                mime_type="audio/wav",
                file_ext="wav",
                duration_ms=duration_ms,
                provider="gemini",
                model=self._model,
            )

        ext = "wav" if "wav" in mime_lower else "mp3" if "mpeg" in mime_lower else "m4a"
        return SynthesizedAudio(
            data=raw_bytes,
            mime_type=raw_mime.split(";")[0].strip(),
            file_ext=ext,
            duration_ms=estimate_speech_duration_ms(cleaned),
            provider="gemini",
            model=self._model,
        )

    async def synthesize(
        self,
        text: str,
        *,
        voice_name: str = "Kore",
    ) -> SynthesizedAudio:
        """Synthesize Thai/English text into a playable audio clip."""
        return await asyncio.to_thread(self._synthesize_sync, text, voice_name)
