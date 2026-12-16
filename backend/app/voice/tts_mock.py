"""Deterministic mock Text-to-Speech client generating valid silent WAV clips."""

from app.voice.types import (
    DEFAULT_PCM_SAMPLE_RATE,
    SynthesizedAudio,
    VoiceError,
    estimate_speech_duration_ms,
    pack_pcm16_to_wav,
)


class MockTTSClient:
    """Produces a compact valid WAV clip offline for unit/integration tests."""

    async def synthesize(
        self,
        text: str,
        *,
        voice_name: str = "Kore",
    ) -> SynthesizedAudio:
        """Generate a valid minimal silent WAV clip with deterministic duration."""
        del voice_name
        cleaned = text.strip()
        if not cleaned:
            raise VoiceError("Cannot synthesize empty text")
        # 0.5s of 16-bit mono PCM silence at 24kHz -> tiny valid WAV file
        pcm = b"\x00\x00" * (DEFAULT_PCM_SAMPLE_RATE // 2)
        wav_bytes, _ = pack_pcm16_to_wav(pcm, sample_rate=DEFAULT_PCM_SAMPLE_RATE)
        return SynthesizedAudio(
            data=wav_bytes,
            mime_type="audio/wav",
            file_ext="wav",
            duration_ms=estimate_speech_duration_ms(cleaned),
            provider="mock",
            model="mock-tts",
        )
