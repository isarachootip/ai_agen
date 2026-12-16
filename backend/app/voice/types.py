"""Shared typed data structures and WAV helper utilities for Voice Note STT/TTS."""

import io
import wave
from dataclasses import dataclass

DEFAULT_PCM_SAMPLE_RATE = 24_000
DEFAULT_PCM_CHANNELS = 1
DEFAULT_PCM_SAMPLE_WIDTH = 2

ALLOWED_VOICE_NAMES: tuple[str, ...] = (
    "Kore",
    "Aoede",
    "Puck",
    "Charon",
    "Fenrir",
    "Leda",
    "alloy",
    "nova",
    "shimmer",
)


class VoiceError(RuntimeError):
    """Raised when speech-to-text or text-to-speech processing fails."""


@dataclass(frozen=True)
class AudioClip:
    """Raw inbound audio clip ready for transcription or archival."""

    data: bytes
    mime_type: str
    duration_ms: int | None = None


@dataclass(frozen=True)
class TranscriptionResult:
    """Structured speech-to-text output returned by an STT provider."""

    text: str
    language: str | None
    duration_ms: int | None
    provider: str
    model: str


@dataclass(frozen=True)
class SynthesizedAudio:
    """Synthesized speech audio clip returned by a TTS provider."""

    data: bytes
    mime_type: str
    file_ext: str
    duration_ms: int
    provider: str
    model: str


def pack_pcm16_to_wav(
    pcm_bytes: bytes,
    *,
    sample_rate: int = DEFAULT_PCM_SAMPLE_RATE,
    channels: int = DEFAULT_PCM_CHANNELS,
    sample_width: int = DEFAULT_PCM_SAMPLE_WIDTH,
) -> tuple[bytes, int]:
    """Wrap raw signed 16-bit PCM bytes into a standard WAV container and return duration_ms."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sample_width)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)

    bytes_per_sec = max(1, sample_rate * channels * sample_width)
    duration_ms = max(500, int((len(pcm_bytes) / bytes_per_sec) * 1000))
    return buf.getvalue(), duration_ms


def estimate_speech_duration_ms(text: str) -> int:
    """Estimate Thai/English speech duration in milliseconds when format metadata is absent."""
    cleaned = text.strip()
    if not cleaned:
        return 1000
    # ~10 Thai chars/sec -> ~100ms per char, clamped between 1s and 60s
    return max(1000, min(60_000, len(cleaned) * 100))
