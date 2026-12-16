"""Google Gemini multimodal Speech-to-Text client via google-genai SDK."""

import asyncio
from typing import Protocol

from google import genai
from google.genai import types as genai_types

from app.rag.embeddings_gemini import resolve_vertexai_flag
from app.voice.types import AudioClip, TranscriptionResult, VoiceError

_STT_PROMPT_TH = (
    "ถอดเสียงจากไฟล์เสียงนี้เป็นข้อความภาษาไทย (หรือภาษาที่ผู้พูดใช้) แบบตรงตามคำพูดจริง "
    "ไม่ต้องอธิบายเพิ่ม ไม่ต้องใส่เครื่องหมายคำพูดหรือคำนำหน้า "
    "หากไฟล์เสียงเงียบ ไม่มีคำพูด หรือฟังไม่ออกเลยให้ตอบเป็นสตริงว่าง"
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


class GeminiSTTClient:
    """Speech-to-text client using Gemini native audio understanding (m4a/ogg/webm/mp3/wav)."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-2.5-flash",
        use_vertexai: bool | None = None,
        client: _GenAIClientLike | None = None,
    ) -> None:
        if not api_key and client is None:
            raise ValueError("GEMINI_API_KEY is required when STT_PROVIDER=gemini")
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

    def _transcribe_sync(self, audio: AudioClip, language_hint: str) -> TranscriptionResult:
        if not audio.data:
            raise VoiceError("Audio payload is empty")
        audio_part = genai_types.Part.from_bytes(data=audio.data, mime_type=audio.mime_type)
        config = genai_types.GenerateContentConfig(temperature=0.0, max_output_tokens=1024)
        try:
            response = self._client.models.generate_content(
                model=self._model,
                contents=[_STT_PROMPT_TH, audio_part],
                config=config,
            )
        except Exception as exc:
            raise VoiceError(f"Gemini STT failed: {exc}") from exc

        transcript = str(getattr(response, "text", "") or "").strip()
        return TranscriptionResult(
            text=transcript,
            language=language_hint,
            duration_ms=audio.duration_ms,
            provider="gemini",
            model=self._model,
        )

    async def transcribe(
        self,
        audio: AudioClip,
        *,
        language_hint: str = "th",
    ) -> TranscriptionResult:
        """Transcribe inbound audio bytes into Thai/multilingual text."""
        return await asyncio.to_thread(self._transcribe_sync, audio, language_hint)
