"""Tests for signed voice media API, embed.js mic UI, and end-to-end Voice Note pipelines."""

from collections.abc import Sequence
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.media import create_media_router
from app.api.widget_script import render_widget_embed_js
from app.channels.base import InboundEvent, UserProfile
from app.core.config import Settings
from app.core.crypto import generate_fernet_key
from app.core.queue import InMemoryJobEnqueuer
from app.core.storage import InMemoryStorage
from app.main import create_app
from app.rag.embeddings import MockEmbedder
from app.rag.types import StructuredLLMResponse
from app.services.debounce import InMemoryBurstDebouncer
from app.services.rate_limit import InMemoryRateLimiter
from app.services.voice_media import sign_voice_media_token, store_voice_clip
from app.voice import MockSTTClient, MockTTSClient
from app.workers.ingest import ingest_document
from app.workers.line_inbound import handle_line_event


class _StubVoiceLLM:
    async def generate_grounded_reply(
        self,
        *,
        system_prompt: str,
        messages: Sequence[dict[str, str]],
        model: str,
        max_tokens: int = 600,
    ) -> StructuredLLMResponse:
        del system_prompt, messages, max_tokens
        return StructuredLLMResponse(
            answer_text="ค่าส่ง 40 บาท ส่งฟรีครบ 500 บาทค่ะ",
            handoff=False,
            handoff_reason=None,
            cited_chunk_indices=[1],
            input_tokens=100,
            output_tokens=20,
            model=model,
        )


class _FakeAudioLineAdapter:
    def __init__(self, *, inbound_audio: bytes, mime: str = "audio/mp4") -> None:
        self._inbound_audio = inbound_audio
        self._mime = mime
        self.sent_text: list[str] = []
        self.sent_audio: list[tuple[str, str, int]] = []

    def verify_signature(self, body: bytes, signature: str, secret: str) -> bool:
        del body, signature, secret
        return True

    def parse_events(self, payload: dict[str, object]) -> list[InboundEvent]:
        del payload
        return []

    async def send_reply(self, reply_token: str, text: str) -> None:
        del reply_token
        self.sent_text.append(text)

    async def send_push(self, external_user_id: str, text: str) -> None:
        del external_user_id
        self.sent_text.append(text)

    async def get_profile(self, external_user_id: str) -> UserProfile:
        return UserProfile(external_user_id=external_user_id, display_name="คุณลูกค้า")

    async def show_loading(self, external_user_id: str, seconds: int = 20) -> None:
        del external_user_id, seconds

    async def download_media(
        self,
        *,
        media_id: str | None = None,
        media_url: str | None = None,
        max_bytes: int = 10_000_000,
    ) -> tuple[bytes, str]:
        del media_id, media_url, max_bytes
        return self._inbound_audio, self._mime

    async def send_audio_reply(
        self, reply_token: str, *, text: str, audio_url: str, duration_ms: int
    ) -> None:
        del reply_token
        self.sent_audio.append((text, audio_url, duration_ms))

    async def send_audio_push(
        self, external_user_id: str, *, text: str, audio_url: str, duration_ms: int
    ) -> None:
        del external_user_id
        self.sent_audio.append((text, audio_url, duration_ms))


async def test_signed_media_router_streams_audio_and_blocks_invalid_tokens() -> None:
    cfg = Settings(fernet_key=generate_fernet_key(), public_api_base_url="https://api.shop.th")
    storage = InMemoryStorage()
    key = await store_voice_clip(
        storage,
        tenant_id=uuid4(),
        conversation_id=uuid4(),
        direction="out",
        data=b"RIFF_FAKE_WAV",
        mime_type="audio/wav",
        ext="wav",
    )
    app = FastAPI()
    app.include_router(create_media_router(storage=storage, settings=cfg))
    valid_tok = sign_voice_media_token(key, mime_type="audio/wav", settings=cfg)
    expired_tok = sign_voice_media_token(key, mime_type="audio/wav", settings=cfg, ttl_seconds=-10)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        ok = await client.get(f"/media/voice/{valid_tok}")
        assert ok.status_code == 200
        assert ok.content == b"RIFF_FAKE_WAV"
        assert ok.headers["content-type"].startswith("audio/wav")

        bad = await client.get(f"/media/voice/{valid_tok}x")
        assert bad.status_code == 403

        exp = await client.get(f"/media/voice/{expired_tok}")
        assert exp.status_code == 403

        missing_tok = sign_voice_media_token(
            f"voice/{uuid4()}/{uuid4()}/missing.wav", mime_type="audio/wav", settings=cfg
        )
        missing = await client.get(f"/media/voice/{missing_tok}")
        assert missing.status_code == 404


def test_widget_embed_js_includes_voice_recording_and_audio_player() -> None:
    js = render_widget_embed_js(
        api_base_url="https://api.shopai.th",
        channel_id=uuid4(),
        shop_name="ร้านเสียงดี",
        greeting="สวัสดีค่ะ",
        accent_color="#0f766e",
    )
    assert "MediaRecorder" in js
    assert "/voice" in js
    assert 'createElement("audio")' in js


@pytest.mark.usefixtures("clean_database")
async def test_voice_note_e2e_widget_bot_settings_and_line_worker(
    test_settings: Settings,
    app_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    cfg = test_settings.model_copy(
        update={
            "fernet_key": generate_fernet_key(),
            "public_api_base_url": "https://api.shopai.th",
            "stt_provider": "mock",
            "tts_provider": "mock",
        }
    )
    storage = InMemoryStorage()
    embedder = MockEmbedder()
    llm = _StubVoiceLLM()
    stt = MockSTTClient()
    tts = MockTTSClient()
    app = create_app(
        cfg,
        storage=storage,
        enqueuer=InMemoryJobEnqueuer(),
        embedder=embedder,
        llm_client=llm,
        stt_client=stt,
        tts_client=tts,
        rate_limiter=InMemoryRateLimiter(),
    )

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        signup = (
            await client.post("/signup", json={"shop_name": "ร้านวอยซ์", "email": "voice@shop.th"})
        ).json()
        tenant_id = UUID(signup["tenant_id"])
        headers = {"Authorization": f"Bearer {signup['access_token']}"}

        # Enable voice_reply_enabled via Bot Settings API
        bot_get = (await client.get("/settings/bot", headers=headers)).json()
        assert bot_get["voice_reply_enabled"] is False
        bot_put = await client.put(
            "/settings/bot",
            headers=headers,
            json={**bot_get, "voice_reply_enabled": True, "voice_name": "Aoede"},
        )
        assert bot_put.status_code == 200
        assert bot_put.json()["voice_reply_enabled"] is True
        assert bot_put.json()["voice_name"] == "Aoede"

        # Upload & ingest KB doc
        up = await client.post(
            "/documents/upload",
            headers=headers,
            files={"file": ("faq.txt", "ค่าส่ง 40 บาท ส่งฟรีครบ 500 บาท".encode(), "text/plain")},
        )
        assert up.status_code == 201
        await ingest_document(
            app_session_factory,
            storage,
            embedder,
            tenant_id=tenant_id,
            document_id=UUID(up.json()["id"]),
        )

        # Create web widget channel
        web_ch = await client.post(
            "/channels",
            headers=headers,
            json={"type": "web", "name": "Web Voice", "accent_color": "#0f766e"},
        )
        assert web_ch.status_code == 201
        channel_id = UUID(web_ch.json()["id"])

        # Send voice clip to Web Widget -> STT -> RAG -> TTS -> signed URL
        voice_resp = await client.post(
            f"/widget/{channel_id}/voice",
            data={"visitor_id": "web_voice_01", "duration_ms": "2400"},
            files={
                "file": (
                    "clip.webm",
                    "TEXT:ค่าจัดส่งกี่บาทคะ".encode(),
                    "audio/webm",
                )
            },
        )
        assert voice_resp.status_code == 200
        body = voice_resp.json()
        assert body["action"] == "replied_voice"
        assert body["transcript"] == "ค่าจัดส่งกี่บาทคะ"
        assert "40 บาท" in body["reply"]
        assert body["audio_url"] and "/media/voice/" in body["audio_url"]

        # Stream synthesized audio via signed URL
        token_path = body["audio_url"].split("/media/voice/", 1)[1]
        stream_resp = await client.get(f"/media/voice/{token_path}")
        assert stream_resp.status_code == 200
        assert stream_resp.content.startswith(b"RIFF")

        # Verify Inbox returns audio_url for both customer & bot voice messages
        inbox_msgs = (
            await client.get(f"/conversations/{body['conversation_id']}/messages", headers=headers)
        ).json()
        assert len(inbox_msgs["items"]) == 2
        assert inbox_msgs["items"][0]["media_type"] == "audio"
        assert inbox_msgs["items"][0]["audio_url"] is not None
        assert inbox_msgs["items"][1]["media_type"] == "audio"
        assert inbox_msgs["items"][1]["audio_url"] is not None

        # Verify LINE audio worker with pre-LLM handoff keyword via voice note
        adapter = _FakeAudioLineAdapter(inbound_audio="TEXT:ขอคุยกับแอดมินหน่อยค่ะ".encode())
        handoff_outcome = await handle_line_event(
            app_session_factory,
            embedder,
            llm,
            InMemoryBurstDebouncer(),
            cfg,
            tenant_id=tenant_id,
            channel_id=channel_id,
            event=InboundEvent(
                event_id="line-voice-handoff",
                external_user_id="U_VOICE_1",
                message_type="audio",
                text=None,
                reply_token="rt-h1",
                timestamp_ms=1700000001000,
                media_id="m_1",
                media_duration_ms=2000,
            ),
            adapter=adapter,
            storage=storage,
            stt_client=stt,
            tts_client=tts,
        )
        assert handoff_outcome.handoff is True
        assert handoff_outcome.action == "handoff_keyword"
        assert len(adapter.sent_text) == 1
