"""Unit tests for pluggable STT & TTS providers (Gemini, OpenAI, Mock) and WAV utils."""

from dataclasses import dataclass

import pytest

from app.core.config import Settings
from app.voice import (
    AudioClip,
    GeminiSTTClient,
    GeminiTTSClient,
    MockSTTClient,
    MockTTSClient,
    OpenAISTTClient,
    OpenAITTSClient,
    VoiceError,
    create_stt_client,
    create_tts_client,
    pack_pcm16_to_wav,
)


class _FakeGeminiModels:
    def __init__(self, response: object) -> None:
        self.response = response
        self.calls: list[dict[str, object]] = []

    def generate_content(self, *, model: str, contents: object, config: object) -> object:
        self.calls.append({"model": model, "contents": contents, "config": config})
        return self.response


class _FakeGeminiClient:
    def __init__(self, response: object) -> None:
        self._models = _FakeGeminiModels(response)

    @property
    def models(self) -> _FakeGeminiModels:
        return self._models


@dataclass
class _FakeInlineData:
    data: bytes
    mime_type: str


@dataclass
class _FakePart:
    inline_data: _FakeInlineData


@dataclass
class _FakeContent:
    parts: list[_FakePart]


@dataclass
class _FakeCandidate:
    content: _FakeContent


@dataclass
class _FakeGeminiResponse:
    text: str = ""
    candidates: list[_FakeCandidate] | None = None


class _FakeOpenAITranscriptions:
    def __init__(self, text: str) -> None:
        self._text = text
        self.last_call: dict[str, object] | None = None

    async def create(
        self, *, model: str, file: tuple[str, bytes, str], language: str
    ) -> object:
        self.last_call = {"model": model, "file": file, "language": language}
        return _FakeGeminiResponse(text=self._text)


class _FakeOpenAISpeechResp:
    def __init__(self, content: bytes) -> None:
        self.content = content


class _FakeOpenAISpeech:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload
        self.last_call: dict[str, object] | None = None

    async def create(
        self, *, model: str, voice: str, input: str, response_format: str
    ) -> _FakeOpenAISpeechResp:
        self.last_call = {
            "model": model,
            "voice": voice,
            "input": input,
            "response_format": response_format,
        }
        return _FakeOpenAISpeechResp(self._payload)


class _FakeOpenAIAudio:
    def __init__(self, *, transcript: str, audio_bytes: bytes) -> None:
        self._transcriptions = _FakeOpenAITranscriptions(transcript)
        self._speech = _FakeOpenAISpeech(audio_bytes)

    @property
    def transcriptions(self) -> _FakeOpenAITranscriptions:
        return self._transcriptions

    @property
    def speech(self) -> _FakeOpenAISpeech:
        return self._speech


class _FakeOpenAIClient:
    def __init__(self, *, transcript: str = "", audio_bytes: bytes = b"") -> None:
        self._audio = _FakeOpenAIAudio(transcript=transcript, audio_bytes=audio_bytes)

    @property
    def audio(self) -> _FakeOpenAIAudio:
        return self._audio


def test_pack_pcm16_to_wav_produces_valid_riff_and_duration() -> None:
    # 1 second of 24kHz 16-bit mono PCM = 48,000 bytes
    pcm = b"\x00\x00" * 24_000
    wav_bytes, duration_ms = pack_pcm16_to_wav(pcm, sample_rate=24_000)
    assert wav_bytes.startswith(b"RIFF")
    assert b"WAVE" in wav_bytes[:16]
    assert duration_ms == 1000


async def test_mock_stt_and_tts_roundtrip() -> None:
    stt = MockSTTClient()
    res = await stt.transcribe(
        AudioClip(data="TEXT:ส่งฟรีเมื่อซื้อครบเท่าไหร่คะ".encode(), mime_type="audio/mp4")
    )
    assert res.text == "ส่งฟรีเมื่อซื้อครบเท่าไหร่คะ"
    assert res.provider == "mock"

    tts = MockTTSClient()
    audio = await tts.synthesize("ส่งฟรีเมื่อซื้อครบ 500 บาทค่ะ")
    assert audio.data.startswith(b"RIFF")
    assert audio.mime_type == "audio/wav"
    assert audio.file_ext == "wav"
    assert audio.duration_ms >= 1000


async def test_gemini_stt_transcribes_audio_clip() -> None:
    fake = _FakeGeminiClient(_FakeGeminiResponse(text="  ค่าจัดส่งกี่บาทคะ  "))
    client = GeminiSTTClient(api_key="", model="gemini-2.5-flash", client=fake)
    result = await client.transcribe(
        AudioClip(data=b"fake-m4a-bytes", mime_type="audio/mp4", duration_ms=3200)
    )
    assert result.text == "ค่าจัดส่งกี่บาทคะ"
    assert result.provider == "gemini"
    assert result.duration_ms == 3200
    assert len(fake.models.calls) == 1


async def test_gemini_tts_wraps_raw_pcm_in_wav() -> None:
    pcm = b"\x01\x00" * 24_000  # 1 second at 24kHz
    resp = _FakeGeminiResponse(
        candidates=[
            _FakeCandidate(
                content=_FakeContent(
                    parts=[_FakePart(inline_data=_FakeInlineData(pcm, "audio/L16;rate=24000"))]
                )
            )
        ]
    )
    fake = _FakeGeminiClient(resp)
    client = GeminiTTSClient(api_key="", model="gemini-2.5-flash-preview-tts", client=fake)
    audio = await client.synthesize("สวัสดีค่ะ", voice_name="Kore")
    assert audio.data.startswith(b"RIFF")
    assert audio.mime_type == "audio/wav"
    assert audio.duration_ms == 1000
    assert audio.provider == "gemini"


async def test_openai_stt_and_tts_clients() -> None:
    fake = _FakeOpenAIClient(transcript="มีไซส์ L ไหมครับ", audio_bytes=b"fake-aac-audio")
    stt = OpenAISTTClient(api_key="", model="gpt-4o-mini-transcribe", client=fake)
    tr = await stt.transcribe(AudioClip(data=b"ogg-bytes", mime_type="audio/ogg"))
    assert tr.text == "มีไซส์ L ไหมครับ"
    assert tr.provider == "openai"

    tts = OpenAITTSClient(api_key="", model="gpt-4o-mini-tts", response_format="aac", client=fake)
    syn = await tts.synthesize("มีไซส์ L พร้อมส่งค่ะ", voice_name="Kore")
    assert syn.data == b"fake-aac-audio"
    assert syn.mime_type == "audio/mp4"
    assert syn.file_ext == "m4a"


async def test_voice_clients_reject_empty_inputs() -> None:
    with pytest.raises(VoiceError):
        await MockSTTClient().transcribe(AudioClip(data=b"", mime_type="audio/mp4"))
    with pytest.raises(VoiceError):
        await MockTTSClient().synthesize("   ")


def test_factory_selects_configured_providers() -> None:
    cfg = Settings(stt_provider="mock", tts_provider="mock")
    assert isinstance(create_stt_client(cfg), MockSTTClient)
    assert isinstance(create_tts_client(cfg), MockTTSClient)
