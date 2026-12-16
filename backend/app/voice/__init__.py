"""Pluggable Voice Note STT and TTS providers (Gemini, OpenAI, Mock)."""

from app.voice.stt import (
    GeminiSTTClient,
    MockSTTClient,
    OpenAISTTClient,
    SpeechToTextClient,
    create_stt_client,
)
from app.voice.tts import (
    GeminiTTSClient,
    MockTTSClient,
    OpenAITTSClient,
    TextToSpeechClient,
    create_tts_client,
)
from app.voice.types import (
    ALLOWED_VOICE_NAMES,
    AudioClip,
    SynthesizedAudio,
    TranscriptionResult,
    VoiceError,
    estimate_speech_duration_ms,
    pack_pcm16_to_wav,
)

__all__ = [
    "ALLOWED_VOICE_NAMES",
    "AudioClip",
    "GeminiSTTClient",
    "GeminiTTSClient",
    "MockSTTClient",
    "MockTTSClient",
    "OpenAISTTClient",
    "OpenAITTSClient",
    "SpeechToTextClient",
    "SynthesizedAudio",
    "TextToSpeechClient",
    "TranscriptionResult",
    "VoiceError",
    "create_stt_client",
    "create_tts_client",
    "estimate_speech_duration_ms",
    "pack_pcm16_to_wav",
]
