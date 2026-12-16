"""Meta Graph API ChannelAdapter for Facebook Messenger and Instagram DM."""

from typing import Literal

import httpx

from app.channels.base import (
    ChannelAPIError,
    InboundEvent,
    ReplyTokenExpiredError,
    UserProfile,
)
from app.channels.meta_parser import parse_meta_events, verify_meta_signature
from app.core.logging import get_logger
from app.services.voice_media import is_safe_meta_media_url

__all__ = [
    "META_GRAPH_BASE_URL",
    "MetaChannelAdapter",
    "MetaPlatform",
    "parse_meta_events",
    "verify_meta_signature",
]

logger = get_logger("app.channels.meta")

MetaPlatform = Literal["facebook", "instagram"]
META_GRAPH_BASE_URL = "https://graph.facebook.com/v21.0"


class MetaChannelAdapter:
    """ChannelAdapter + AudioCapableAdapter targeting Meta Graph API v21.0."""

    def __init__(
        self,
        *,
        page_access_token: str,
        platform: MetaPlatform = "facebook",
        api_base_url: str = META_GRAPH_BASE_URL,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._token = page_access_token
        self._platform = platform
        self._api_base = api_base_url.rstrip("/")
        self._client = http_client

    def verify_signature(self, body: bytes, signature: str, secret: str) -> bool:
        return verify_meta_signature(body, signature, secret)

    def parse_events(self, payload: dict[str, object]) -> list[InboundEvent]:
        return parse_meta_events(payload)

    async def _post(self, path: str, json_body: dict[str, object]) -> httpx.Response:
        url = f"{self._api_base}{path}"
        params = {"access_token": self._token}
        if self._client is not None:
            return await self._client.post(url, params=params, json=json_body)
        async with httpx.AsyncClient(timeout=10.0) as client:
            return await client.post(url, params=params, json=json_body)

    async def _get(self, path: str, params: dict[str, str]) -> httpx.Response:
        url = f"{self._api_base}{path}"
        merged = {**params, "access_token": self._token}
        if self._client is not None:
            return await self._client.get(url, params=merged)
        async with httpx.AsyncClient(timeout=10.0) as client:
            return await client.get(url, params=merged)

    async def send_reply(self, reply_token: str, text: str) -> None:
        """Meta platforms do not use ephemeral reply tokens; defer to send_push."""
        del reply_token, text
        raise ReplyTokenExpiredError("Meta Graph API uses send_push directly")

    async def send_push(self, external_user_id: str, text: str) -> None:
        """Send an outbound text message via Meta Graph API /me/messages."""
        payload: dict[str, object] = {
            "messaging_type": "RESPONSE",
            "recipient": {"id": external_user_id},
            "message": {"text": text[:2000]},
        }
        resp = await self._post("/me/messages", payload)
        if resp.status_code >= 400:
            raise ChannelAPIError(
                f"Meta {self._platform} send failed ({resp.status_code}): {resp.text[:250]}"
            )

    async def send_audio_reply(
        self, reply_token: str, *, text: str, audio_url: str, duration_ms: int
    ) -> None:
        del reply_token, text, audio_url, duration_ms
        raise ReplyTokenExpiredError("Meta Graph API uses send_audio_push directly")

    async def send_audio_push(
        self, external_user_id: str, *, text: str, audio_url: str, duration_ms: int
    ) -> None:
        """Send text followed by an audio attachment via Meta Graph API /me/messages."""
        del duration_ms
        await self.send_push(external_user_id, text)
        audio_payload: dict[str, object] = {
            "messaging_type": "RESPONSE",
            "recipient": {"id": external_user_id},
            "message": {
                "attachment": {
                    "type": "audio",
                    "payload": {"url": audio_url, "is_reusable": False},
                }
            },
        }
        resp = await self._post("/me/messages", audio_payload)
        if resp.status_code >= 400:
            raise ChannelAPIError(
                f"Meta {self._platform} audio send failed ({resp.status_code}): {resp.text[:250]}"
            )

    async def download_media(
        self,
        *,
        media_id: str | None = None,
        media_url: str | None = None,
        max_bytes: int = 10 * 1024 * 1024,
    ) -> tuple[bytes, str]:
        """Download inbound Meta CDN audio attachment after SSRF host validation."""
        del media_id
        if not media_url or not is_safe_meta_media_url(media_url):
            raise ChannelAPIError("Meta media URL is missing or failed SSRF host validation")
        if self._client is not None:
            resp = await self._client.get(media_url)
        else:
            async with httpx.AsyncClient(timeout=20.0, follow_redirects=False) as client:
                resp = await client.get(media_url)
        if resp.status_code != 200:
            raise ChannelAPIError(
                f"Meta media download failed ({resp.status_code}): {resp.text[:200]}"
            )
        if len(resp.content) > max_bytes:
            raise ChannelAPIError(f"Meta media exceeds max_bytes ({max_bytes})")
        mime = resp.headers.get("content-type", "audio/mp4").split(";")[0].strip() or "audio/mp4"
        return resp.content, mime

    async def get_profile(self, external_user_id: str) -> UserProfile:
        """Fetch customer display name from Meta Graph API (non-fatal on privacy restrictions)."""
        fields = "name,username" if self._platform == "instagram" else "name,first_name,last_name"
        try:
            resp = await self._get(f"/{external_user_id}", {"fields": fields})
            if resp.status_code == 200:
                data = resp.json()
                name = str(data.get("name", "")).strip()
                if not name:
                    first = str(data.get("first_name", "")).strip()
                    last = str(data.get("last_name", "")).strip()
                    name = f"{first} {last}".strip() or str(data.get("username", "")).strip()
                if name:
                    return UserProfile(external_user_id=external_user_id, display_name=name)
        except Exception as exc:
            logger.warning(
                "meta_profile_lookup_failed",
                platform=self._platform,
                user_id=external_user_id,
                error=str(exc),
            )
        return UserProfile(external_user_id=external_user_id, display_name=None)

    async def show_loading(self, external_user_id: str, seconds: int = 20) -> None:
        """Trigger native Meta 'typing_on' indicator (best-effort)."""
        del seconds
        try:
            await self._post(
                "/me/messages",
                {"recipient": {"id": external_user_id}, "sender_action": "typing_on"},
            )
        except Exception:
            logger.debug("meta_typing_indicator_skipped", user_id=external_user_id)
