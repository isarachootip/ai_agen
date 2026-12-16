"""Unit tests for LINE, Meta, Web audio adapter extensions and voice media security."""

import json
from uuid import uuid4

import httpx
import pytest

from app.channels.base import ChannelAPIError
from app.channels.line import LineChannelAdapter, parse_line_events
from app.channels.meta import MetaChannelAdapter, parse_meta_events
from app.channels.web import WebWidgetChannelAdapter
from app.core.config import Settings
from app.services.voice_media import (
    is_safe_meta_media_url,
    sign_voice_media_token,
    validate_audio_clip,
    verify_voice_media_token,
)
from app.voice.types import VoiceError


def test_parse_line_audio_event() -> None:
    payload: dict[str, object] = {
        "events": [
            {
                "type": "message",
                "webhookEventId": "evt-audio-1",
                "replyToken": "rt-audio-1",
                "timestamp": 1700000000000,
                "source": {"type": "user", "userId": "U12345"},
                "message": {"id": "999888777", "type": "audio", "duration": 4200},
            }
        ]
    }
    events = parse_line_events(payload)
    assert len(events) == 1
    ev = events[0]
    assert ev.message_type == "audio"
    assert ev.media_id == "999888777"
    assert ev.media_duration_ms == 4200
    assert ev.media_mime_type == "audio/mp4"


def test_parse_meta_audio_event() -> None:
    payload: dict[str, object] = {
        "entry": [
            {
                "messaging": [
                    {
                        "sender": {"id": "PSID_99"},
                        "timestamp": 1700000000123,
                        "message": {
                            "mid": "m_audio_1",
                            "attachments": [
                                {
                                    "type": "audio",
                                    "payload": {
                                        "url": "https://cdn.fbsbx.com/v/t59.3654-21/clip.mp4"
                                    },
                                }
                            ],
                        },
                    }
                ]
            }
        ]
    }
    events = parse_meta_events(payload)
    assert len(events) == 1
    assert events[0].message_type == "audio"
    assert events[0].media_url == "https://cdn.fbsbx.com/v/t59.3654-21/clip.mp4"


async def test_line_adapter_download_media_and_send_audio_reply() -> None:
    captured: list[tuple[str, str, bytes]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append((request.method, str(request.url), request.content))
        if request.url.path.endswith("/content"):
            return httpx.Response(200, content=b"FAKE_M4A", headers={"Content-Type": "audio/mp4"})
        return httpx.Response(200, json={})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        adapter = LineChannelAdapter(channel_access_token="tok-123", http_client=client)
        raw, mime = await adapter.download_media(media_id="999888777")
        assert raw == b"FAKE_M4A"
        assert mime == "audio/mp4"

        await adapter.send_audio_reply(
            "rt-1",
            text="ค่าส่ง 40 บาทค่ะ",
            audio_url="https://api.shop.test/media/voice/tok",
            duration_ms=2500,
        )

    assert captured[0][1] == "https://api-data.line.me/v2/bot/message/999888777/content"
    sent_body = json.loads(captured[1][2].decode("utf-8"))
    assert sent_body["replyToken"] == "rt-1"
    assert len(sent_body["messages"]) == 2
    assert sent_body["messages"][0]["type"] == "text"
    assert sent_body["messages"][1]["type"] == "audio"
    assert sent_body["messages"][1]["duration"] == 2500


async def test_meta_adapter_ssrf_guard_and_audio_push() -> None:
    sent_payloads: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, content=b"META_AUDIO", headers={"Content-Type": "audio/mp4"})
        sent_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"message_id": "mid.1"})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        adapter = MetaChannelAdapter(page_access_token="page-tok", http_client=client)

        with pytest.raises(ChannelAPIError):
            await adapter.download_media(media_url="http://169.254.169.254/latest/meta-data")

        raw, mime = await adapter.download_media(
            media_url="https://cdn.fbsbx.com/v/audio/clip.mp4"
        )
        assert raw == b"META_AUDIO"
        assert mime == "audio/mp4"

        await adapter.send_audio_push(
            "PSID_1",
            text="พร้อมส่งค่ะ",
            audio_url="https://api.shop.test/media/voice/tok",
            duration_ms=2000,
        )

    assert len(sent_payloads) == 2
    assert sent_payloads[0]["message"] == {"text": "พร้อมส่งค่ะ"}
    assert sent_payloads[1]["message"]["attachment"]["type"] == "audio"  # type: ignore[index]


async def test_web_adapter_records_pushed_audio() -> None:
    adapter = WebWidgetChannelAdapter(visitor_name="สมชาย")
    await adapter.send_audio_push(
        "web_123",
        text="ตอบแล้วค่ะ",
        audio_url="https://api.shop.test/media/voice/abc",
        duration_ms=3000,
    )
    assert adapter.last_pushed_text == "ตอบแล้วค่ะ"
    assert adapter.last_pushed_audio_url == "https://api.shop.test/media/voice/abc"
    assert adapter.last_pushed_duration_ms == 3000


def test_voice_media_token_signing_validation_and_ssrf() -> None:
    settings = Settings(fernet_key="test-secret-key", voice_media_url_ttl_seconds=60)
    key = f"voice/{uuid4()}/{uuid4()}/out_abc.wav"
    token = sign_voice_media_token(key, mime_type="audio/wav", settings=settings, now_ts=1000)

    resolved_key, resolved_mime = verify_voice_media_token(token, settings=settings, now_ts=1030)
    assert resolved_key == key
    assert resolved_mime == "audio/wav"

    with pytest.raises(ValueError, match="expired"):
        verify_voice_media_token(token, settings=settings, now_ts=1061)

    with pytest.raises(ValueError, match="signature"):
        verify_voice_media_token(token + "tamper", settings=settings, now_ts=1010)

    with pytest.raises(ValueError, match="voice/"):
        sign_voice_media_token("docs/secret.pdf", mime_type="audio/wav", settings=settings)

    assert is_safe_meta_media_url("https://scontent.fbcdn.net/v/audio.m4a") is True
    assert is_safe_meta_media_url("https://evil.example.com/fbcdn.net/audio.m4a") is False
    assert is_safe_meta_media_url("http://cdn.fbsbx.com/audio.m4a") is False

    with pytest.raises(VoiceError):
        validate_audio_clip(b"abc", "application/pdf", max_bytes=1000)
    with pytest.raises(VoiceError):
        validate_audio_clip(b"x" * 20, "audio/wav", max_bytes=10)
