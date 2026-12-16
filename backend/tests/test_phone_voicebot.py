"""Unit and WebSocket bridge tests for Phase 3 Phone / SIP Call Center Voicebot."""

import base64
import hashlib
import hmac
from array import array
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient

from app.channels.phone import (
    TwilioCallTransferClient,
    build_connect_stream_twiml,
    build_transfer_twiml,
    is_valid_e164_phone,
    sign_phone_stream_token,
    verify_phone_stream_token,
    verify_twilio_signature,
)
from app.core.config import Settings
from app.rag.embeddings import MockEmbedder
from app.rag.types import RetrievedChunk
from app.services.phone_stream_bridge import run_twilio_media_stream_bridge
from app.voice.realtime import (
    LiveToolExecutor,
    MockRealtimeVoiceProvider,
    RealtimeSessionConfig,
)
from app.voice.telephony_codec import (
    decode_mulaw_to_pcm16,
    encode_pcm16_to_mulaw,
    mulaw_8k_to_pcm16_16k,
    pcm16_24k_to_mulaw_8k,
)


def test_telephony_mulaw_codec_roundtrip_and_resampling_lengths() -> None:
    samples = array("h", [0, 500, -500, 4000, -4000, 16000, -16000, 30000])
    ulaw = encode_pcm16_to_mulaw(samples.tobytes())
    assert len(ulaw) == len(samples)

    decoded_bytes = decode_mulaw_to_pcm16(ulaw)
    decoded = array("h")
    decoded.frombytes(decoded_bytes)
    assert len(decoded) == len(samples)
    for orig, rec in zip(samples, decoded, strict=True):
        # G.711 mu-law quantization stays well within ~5% tolerance
        assert abs(orig - rec) <= max(64, int(abs(orig) * 0.05))

    # 8kHz -> 16kHz doubles sample count (2 bytes/sample => 4x byte length)
    pcm16k = mulaw_8k_to_pcm16_16k(ulaw)
    assert len(pcm16k) == len(ulaw) * 4

    # 24kHz PCM16 -> 8kHz mu-law (3 samples * 2 bytes = 6 bytes -> 1 byte)
    pcm24k = array("h", [1000] * 240).tobytes()
    ulaw_out = pcm16_24k_to_mulaw_8k(pcm24k)
    assert len(ulaw_out) == 80


def test_twilio_signature_twiml_escaping_and_stream_tokens() -> None:
    url = "https://api.shopai.th/webhooks/phone/11111111-1111-1111-1111-111111111111"
    params = {"CallSid": "CA12345", "From": "+66812345678", "To": "+6621234567"}
    token = "twilio_auth_secret_999"
    payload = url + "".join(f"{k}{params[k]}" for k in sorted(params))
    digest = hmac.new(token.encode(), payload.encode(), hashlib.sha1).digest()
    sig = base64.b64encode(digest).decode()

    assert verify_twilio_signature(url, params, sig, token) is True
    assert verify_twilio_signature(url, params, sig + "x", token) is False
    assert verify_twilio_signature(url, params, "", token) is False

    assert is_valid_e164_phone("+66812345678") is True
    assert is_valid_e164_phone("081-234-5678") is False

    twiml = build_connect_stream_twiml(
        stream_ws_url="wss://api.shopai.th/webhooks/phone/1/stream",
        stream_token="tok<1>&2",
        caller_number="+66812345678",
        call_sid="CA123",
    )
    assert "<Connect><Stream" in twiml
    assert "tok&lt;1&gt;&amp;2" in twiml

    transfer_xml = build_transfer_twiml(
        message_th="กำลังโอนสาย <แอดมิน>", handoff_phone_number="+66812345678"
    )
    assert "<Dial>+66812345678</Dial>" in transfer_xml
    assert "&lt;แอดมิน&gt;" in transfer_xml

    # Invalid phone omits <Dial> safely
    no_dial = build_transfer_twiml(message_th="สวัสดี", handoff_phone_number="bad</Dial>")
    assert "<Dial>" not in no_dial

    cfg = Settings(fernet_key="phone-secret-key")
    ch_id, tenant_id = uuid4(), uuid4()
    tok = sign_phone_stream_token(
        tenant_id=tenant_id,
        channel_id=ch_id,
        call_sid="CA999",
        caller_number="+66811111111",
        settings=cfg,
        ttl_seconds=60,
        now_ts=1000,
    )
    verified = verify_phone_stream_token(tok, expected_channel_id=ch_id, settings=cfg, now_ts=1030)
    assert verified.tenant_id == tenant_id
    assert verified.call_sid == "CA999"

    with pytest.raises(ValueError, match="expired"):
        verify_phone_stream_token(tok, expected_channel_id=ch_id, settings=cfg, now_ts=1061)

    with pytest.raises(ValueError, match="channel mismatch"):
        verify_phone_stream_token(tok, expected_channel_id=uuid4(), settings=cfg, now_ts=1010)


async def test_twilio_call_transfer_client_posts_dial_twiml() -> None:
    captured: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append((str(request.url), request.content.decode("utf-8")))
        return httpx.Response(200, json={"sid": "CA555", "status": "in-progress"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        transfer = TwilioCallTransferClient(
            account_sid="AC123", auth_token="secret", http_client=client
        )
        ok = await transfer.transfer_call(
            "CA555", handoff_phone_number="+66899999999", message_th="โอนสายให้เจ้าหน้าที่ค่ะ"
        )
    assert ok is True
    assert captured[0][0].endswith("/Accounts/AC123/Calls/CA555.json")
    assert "%2B66899999999" in captured[0][1] or "+66899999999" in captured[0][1]


def test_twilio_media_stream_bridge_rag_audio_and_dtmf_live_transfer() -> None:
    async def _fake_search(_query: str) -> list[RetrievedChunk]:
        return [
            RetrievedChunk(
                chunk_id=uuid4(),
                document_id=uuid4(),
                filename="faq.txt",
                page=1,
                chunk_index=0,
                content="ส่งฟรีเมื่อซื้อครบ 500 บาท",
                rrf_score=0.95,
            )
        ]

    transfers: list[tuple[str, str]] = []

    async def _fake_transfer(call_sid: str, fallback: str) -> bool:
        transfers.append((call_sid, fallback))
        return True

    app = FastAPI()
    provider = MockRealtimeVoiceProvider()
    tenant_id = uuid4()

    @app.websocket("/test-twilio-stream")
    async def _ws(websocket: WebSocket) -> None:
        await websocket.accept()
        executor = LiveToolExecutor(
            session_factory=None,  # type: ignore[arg-type]
            embedder=MockEmbedder(),
            tenant_id=tenant_id,
            conversation_id=None,
            fallback_message="ขออนุญาตโอนสายให้แอดมินค่ะ",
            search_fn=_fake_search,
        )
        async with provider.open_session(RealtimeSessionConfig(system_instruction="test")) as sess:
            await run_twilio_media_stream_bridge(
                websocket,
                sess,
                executor,
                stream_sid="MZ_STREAM_1",
                call_sid="CA_CALL_1",
                session_factory=None,
                tenant_id=tenant_id,
                voice_session_id=None,
                conversation_id=None,
                model="mock-live-voice",
                max_session_seconds=30,
                transfer_fn=_fake_transfer,
            )

    client = TestClient(app)
    with client.websocket_connect("/test-twilio-stream") as ws:
        # 1. Send mu-law media + audio_end -> model calls RAG -> responds with mu-law media frame
        ulaw_b64 = base64.b64encode(b"\xff" * 160).decode("ascii")
        ws.send_json({"event": "media", "media": {"payload": ulaw_b64}})
        ws.send_json({"event": "audio_end"})
        reply_frame = ws.receive_json()
        assert reply_frame["event"] == "media"
        assert reply_frame["streamSid"] == "MZ_STREAM_1"
        decoded_reply = base64.b64decode(reply_frame["media"]["payload"])
        assert len(decoded_reply) > 0

        # 2. Caller presses DTMF '0' -> triggers handoff + live call transfer
        ws.send_json({"event": "dtmf", "dtmf": {"digit": "0"}})
        handoff_frame = ws.receive_json()
        assert handoff_frame["event"] == "media"
        ws.send_json({"event": "stop"})

    assert len(transfers) == 1
    assert transfers[0][0] == "CA_CALL_1"
