"""Unit and WebSocket bridge tests for Phase 2 Real-time Web Voicebot."""

import base64
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import uuid4

from fastapi import FastAPI, WebSocket
from fastapi.testclient import TestClient

from app.api.widget_script import render_widget_embed_js
from app.core.config import Settings
from app.rag.embeddings import MockEmbedder
from app.rag.types import RetrievedChunk
from app.services.voice_live_bridge import run_websocket_voice_bridge
from app.voice.realtime import (
    TOOL_HANDOFF_HUMAN,
    TOOL_SEARCH_KB,
    GeminiLiveVoiceProvider,
    LiveToolExecutor,
    MockRealtimeVoiceProvider,
    RealtimeSessionConfig,
    RealtimeToolCall,
    build_live_voice_system_instruction,
    create_realtime_voice_provider,
    resolve_realtime_voice_provider,
)


@dataclass
class _FakeInlineData:
    data: bytes


@dataclass
class _FakePart:
    inline_data: _FakeInlineData


@dataclass
class _FakeTurn:
    parts: list[_FakePart]


@dataclass
class _FakeText:
    text: str


@dataclass
class _FakeServerContent:
    interrupted: bool = False
    turn_complete: bool = False
    input_transcription: _FakeText | None = None
    output_transcription: _FakeText | None = None
    model_turn: _FakeTurn | None = None


@dataclass
class _FakeFnCall:
    id: str
    name: str
    args: dict[str, object]


@dataclass
class _FakeToolCall:
    function_calls: list[_FakeFnCall]


@dataclass
class _FakeRawMessage:
    server_content: _FakeServerContent | None = None
    tool_call: _FakeToolCall | None = None


class _FakeRawLiveSession:
    def __init__(self, messages: list[_FakeRawMessage]) -> None:
        self._messages = messages
        self.sent_audio: list[object] = []
        self.sent_text: list[object] = []
        self.sent_tools: list[object] = []
        self.closed = False

    async def send_realtime_input(self, **kwargs: object) -> None:
        self.sent_audio.append(kwargs)

    async def send_client_content(self, **kwargs: object) -> None:
        self.sent_text.append(kwargs)

    async def send_tool_response(self, **kwargs: object) -> None:
        self.sent_tools.append(kwargs)

    async def receive(self) -> AsyncIterator[object]:
        for m in self._messages:
            yield m

    async def close(self) -> None:
        self.closed = True


class _FakeGeminiLiveConnector:
    def __init__(self, raw_session: _FakeRawLiveSession) -> None:
        self._raw = raw_session
        self.last_model: str | None = None

    @asynccontextmanager
    async def connect(
        self, *, model: str, config: object
    ) -> AsyncIterator[_FakeRawLiveSession]:
        del config
        self.last_model = model
        yield self._raw


class _FakeGeminiAio:
    def __init__(self, raw_session: _FakeRawLiveSession) -> None:
        self._live = _FakeGeminiLiveConnector(raw_session)

    @property
    def live(self) -> _FakeGeminiLiveConnector:
        return self._live


class _FakeGeminiLiveClient:
    def __init__(self, raw_session: _FakeRawLiveSession) -> None:
        self._aio = _FakeGeminiAio(raw_session)

    @property
    def aio(self) -> _FakeGeminiAio:
        return self._aio


def test_live_voice_prompt_and_provider_factories() -> None:
    prompt = build_live_voice_system_instruction(
        shop_name="ร้านสยามสไตล์",
        tone="สุภาพ (ค่ะ)",
        greeting="สวัสดีค่ะ",
        fallback_message="ขอให้แอดมินติดต่อกลับนะคะ",
        handoff_keywords=["แอดมิน", "คุยกับคน"],
    )
    assert "ร้านสยามสไตล์" in prompt
    assert TOOL_SEARCH_KB in prompt
    assert TOOL_HANDOFF_HUMAN in prompt

    cfg = Settings(app_env="test", voice_live_provider="mock")
    assert isinstance(create_realtime_voice_provider(cfg), MockRealtimeVoiceProvider)

    # Empty key in dev/test safely resolves to mock provider
    cfg_dev = Settings(app_env="development", voice_live_provider="gemini", gemini_api_key="")
    assert isinstance(resolve_realtime_voice_provider(cfg_dev), MockRealtimeVoiceProvider)


async def test_gemini_live_session_translates_audio_barge_in_and_tool_calls() -> None:
    raw = _FakeRawLiveSession(
        messages=[
            _FakeRawMessage(server_content=_FakeServerContent(interrupted=True)),
            _FakeRawMessage(
                server_content=_FakeServerContent(
                    input_transcription=_FakeText("ค่าส่งเท่าไหร่คะ")
                )
            ),
            _FakeRawMessage(
                tool_call=_FakeToolCall(
                    function_calls=[
                        _FakeFnCall(
                            id="fc-1", name=TOOL_SEARCH_KB, args={"query": "ค่าจัดส่ง"}
                        )
                    ]
                )
            ),
            _FakeRawMessage(
                server_content=_FakeServerContent(
                    output_transcription=_FakeText("ค่าส่ง 40 บาทค่ะ"),
                    model_turn=_FakeTurn(parts=[_FakePart(inline_data=_FakeInlineData(b"\x01\x02"))]),
                    turn_complete=True,
                )
            ),
        ]
    )
    provider = GeminiLiveVoiceProvider(api_key="", client=_FakeGeminiLiveClient(raw))
    async with provider.open_session(RealtimeSessionConfig(system_instruction="test")) as sess:
        await sess.send_audio_pcm(b"\x00\x00\x01\x00")
        await sess.end_audio_turn()
        await sess.send_tool_result("fc-1", TOOL_SEARCH_KB, {"found": True})
        events = [ev async for ev in sess.events()]

    event_types = [ev.event_type for ev in events]
    assert event_types == [
        "interrupted",
        "input_transcript",
        "tool_call",
        "output_transcript",
        "audio",
        "turn_complete",
    ]
    assert events[2].tool_call is not None
    assert events[2].tool_call.name == TOOL_SEARCH_KB
    assert events[4].audio_pcm == b"\x01\x02"
    assert len(raw.sent_audio) == 2
    assert len(raw.sent_tools) == 1


async def test_live_tool_executor_search_and_playground_handoff() -> None:
    async def _fake_search(query: str) -> list[RetrievedChunk]:
        assert "ค่าส่ง" in query
        return [
            RetrievedChunk(
                chunk_id=uuid4(),
                document_id=uuid4(),
                filename="policy.txt",
                page=1,
                chunk_index=0,
                content="ค่าส่ง 40 บาท ส่งฟรีครบ 500 บาท",
                rrf_score=0.9,
            )
        ]

    executor = LiveToolExecutor(
        session_factory=None,  # type: ignore[arg-type]
        embedder=MockEmbedder(),
        tenant_id=uuid4(),
        conversation_id=None,
        fallback_message="ขอให้แอดมินติดต่อกลับนะคะ",
        search_fn=_fake_search,
    )
    search_res, handed = await executor.execute(
        RealtimeToolCall(call_id="c1", name=TOOL_SEARCH_KB, args={"query": "ค่าส่งกี่บาท"})
    )
    assert handed is False
    assert search_res["found"] is True

    ho_res, handed2 = await executor.execute(
        RealtimeToolCall(
            call_id="c2",
            name=TOOL_HANDOFF_HUMAN,
            args={"reason": "customer_requested_admin", "customer_question": "ขอคุยแอดมิน"},
        )
    )
    assert handed2 is True
    assert ho_res["handoff_executed"] is True
    assert ho_res["playground_simulation"] is True


def test_websocket_bridge_full_duplex_rag_and_handoff() -> None:
    async def _fake_search(_query: str) -> list[RetrievedChunk]:
        return [
            RetrievedChunk(
                chunk_id=uuid4(),
                document_id=uuid4(),
                filename="shipping.txt",
                page=1,
                chunk_index=0,
                content="ค่าจัดส่ง 40 บาท ส่งฟรีเมื่อซื้อครบ 500 บาท",
                rrf_score=0.95,
            )
        ]

    app = FastAPI()
    provider = MockRealtimeVoiceProvider()
    tenant_id = uuid4()

    @app.websocket("/test-live")
    async def _ws_endpoint(websocket: WebSocket) -> None:
        await websocket.accept()
        executor = LiveToolExecutor(
            session_factory=None,  # type: ignore[arg-type]
            embedder=MockEmbedder(),
            tenant_id=tenant_id,
            conversation_id=None,
            fallback_message="ขอให้แอดมินดูแลต่อนะคะ",
            search_fn=_fake_search,
        )
        async with provider.open_session(RealtimeSessionConfig(system_instruction="test")) as sess:
            await run_websocket_voice_bridge(
                websocket,
                sess,
                executor,
                session_factory=None,
                tenant_id=tenant_id,
                voice_session_id=None,
                conversation_id=None,
                model="mock-live-voice",
                max_session_seconds=30,
            )

    client = TestClient(app)
    with client.websocket_connect("/test-live") as ws:
        # 1. Stream PCM audio with embedded text -> RAG search -> audio + final caption
        b64 = base64.b64encode("TEXT:ค่าจัดส่งกี่บาทคะ".encode()).decode("ascii")
        ws.send_json({"type": "audio", "data": b64})
        ws.send_json({"type": "audio_end"})

        received: list[dict[str, object]] = []
        for _ in range(8):
            msg = ws.receive_json()
            received.append(msg)
            if msg.get("type") == "transcript" and msg.get("role") == "bot" and msg.get("final"):
                break

        types_seen = [str(m["type"]) for m in received]
        assert "tool_status" in types_seen
        assert "audio" in types_seen
        final_bot = [
            m
            for m in received
            if m.get("type") == "transcript" and m.get("role") == "bot" and m.get("final")
        ]
        assert final_bot and "40 บาท" in str(final_bot[0]["text"])

        # 2. Send handoff utterance -> triggers handoff event
        ws.send_json({"type": "text", "text": "ขอคุยกับแอดมินหน่อยค่ะ"})
        handoff_seen = False
        for _ in range(8):
            msg = ws.receive_json()
            if msg.get("type") == "handoff":
                handoff_seen = True
            if msg.get("type") == "transcript" and msg.get("role") == "bot" and msg.get("final"):
                break
        assert handoff_seen is True
        ws.send_json({"type": "close"})


def test_widget_embed_js_exposes_live_voice_call_when_enabled() -> None:
    js = render_widget_embed_js(
        api_base_url="https://api.shopai.th",
        channel_id=uuid4(),
        shop_name="ร้านโทรสด",
        greeting="สวัสดีค่ะ",
        accent_color="#0f766e",
        realtime_voice_enabled=True,
    )
    assert "initLiveVoice" in js
    assert '"realtimeVoice": true' in js
    assert "/live?visitor_id=" in js
    assert "📞 โทรสด" in js
