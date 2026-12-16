"""Embeddable Web Chat Widget ChannelAdapter implementation."""

import hashlib
import hmac
import time
from uuid import uuid4

from app.channels.base import ChannelAPIError, InboundEvent, ReplyTokenExpiredError, UserProfile


def verify_widget_signature(body: bytes, signature: str, secret: str) -> bool:
    """Verify optional HMAC-SHA256 hex signature for signed widget integrations."""
    if not signature or not secret:
        return False
    cleaned = signature.strip()
    if cleaned.startswith("sha256="):
        cleaned = cleaned[7:]
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, cleaned.lower())


class WebWidgetChannelAdapter:
    """ChannelAdapter + AudioCapableAdapter for the embeddable web chat widget.

    Outbound messages are persisted by the shared RAG/inbox services and read by the
    browser widget via `GET /widget/{channel_id}/messages`, so `send_push` and
    `send_audio_push` record the latest bot reply in memory for synchronous widget
    responses and stay a safe no-op when human agents reply from the dashboard inbox.
    """

    def __init__(self, *, visitor_name: str | None = None) -> None:
        self._visitor_name = (visitor_name or "").strip() or None
        self.last_pushed_text: str | None = None
        self.last_pushed_audio_url: str | None = None
        self.last_pushed_duration_ms: int | None = None

    def verify_signature(self, body: bytes, signature: str, secret: str) -> bool:
        return verify_widget_signature(body, signature, secret)

    def parse_events(self, payload: dict[str, object]) -> list[InboundEvent]:
        visitor_id = str(payload.get("visitor_id", "")).strip()
        text = str(payload.get("text", "")).strip()
        if not visitor_id or not text:
            return []
        event_id = str(payload.get("event_id", "")).strip() or f"web-{uuid4().hex}"
        return [
            InboundEvent(
                event_id=event_id,
                external_user_id=visitor_id,
                message_type="text",
                text=text,
                reply_token=None,
                timestamp_ms=int(time.time() * 1000),
            )
        ]

    async def send_reply(self, reply_token: str, text: str) -> None:
        del reply_token, text
        raise ReplyTokenExpiredError("Web widget delivers replies via send_push / persistence")

    async def send_push(self, external_user_id: str, text: str) -> None:
        del external_user_id
        self.last_pushed_text = text

    async def send_audio_reply(
        self, reply_token: str, *, text: str, audio_url: str, duration_ms: int
    ) -> None:
        del reply_token, text, audio_url, duration_ms
        raise ReplyTokenExpiredError("Web widget delivers audio via send_audio_push")

    async def send_audio_push(
        self, external_user_id: str, *, text: str, audio_url: str, duration_ms: int
    ) -> None:
        del external_user_id
        self.last_pushed_text = text
        self.last_pushed_audio_url = audio_url
        self.last_pushed_duration_ms = duration_ms

    async def download_media(
        self,
        *,
        media_id: str | None = None,
        media_url: str | None = None,
        max_bytes: int = 10 * 1024 * 1024,
    ) -> tuple[bytes, str]:
        del media_id, media_url, max_bytes
        raise ChannelAPIError("Web widget uploads audio directly rather than remote download")

    async def get_profile(self, external_user_id: str) -> UserProfile:
        return UserProfile(
            external_user_id=external_user_id,
            display_name=self._visitor_name or f"ผู้เยี่ยมชม {external_user_id[-6:]}",
        )

    async def show_loading(self, external_user_id: str, seconds: int = 20) -> None:
        del external_user_id, seconds
