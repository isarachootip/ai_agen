"""LINE Messaging API ChannelAdapter implementation using async httpx."""

from typing import cast

import httpx

from app.channels.base import (
    ChannelAPIError,
    InboundEvent,
    ReplyTokenExpiredError,
    UserProfile,
)
from app.channels.line_parser import parse_line_events, verify_line_signature
from app.core.logging import get_logger

__all__ = [
    "LINE_API_BASE_URL",
    "LINE_DATA_API_BASE_URL",
    "LINE_MAX_TEXT_LENGTH",
    "LineChannelAdapter",
    "parse_line_events",
    "verify_line_signature",
]

LINE_API_BASE_URL = "https://api.line.me"
LINE_DATA_API_BASE_URL = "https://api-data.line.me"
LINE_MAX_TEXT_LENGTH = 5000

logger = get_logger("app.channels.line")


class LineChannelAdapter:
    """Async LINE Messaging API client implementing ChannelAdapter + AudioCapableAdapter."""

    def __init__(
        self,
        *,
        channel_access_token: str,
        http_client: httpx.AsyncClient | None = None,
        api_base_url: str = LINE_API_BASE_URL,
        data_api_base_url: str = LINE_DATA_API_BASE_URL,
    ) -> None:
        self._access_token = channel_access_token
        self._http_client = http_client
        self._api_base_url = api_base_url.rstrip("/")
        self._data_api_base_url = data_api_base_url.rstrip("/")

    def _headers(self, *, json_content: bool = True) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._access_token}"}
        if json_content:
            headers["Content-Type"] = "application/json"
        return headers

    def verify_signature(self, body: bytes, signature: str, secret: str) -> bool:
        return verify_line_signature(body, signature, secret)

    def parse_events(self, payload: dict[str, object]) -> list[InboundEvent]:
        return parse_line_events(payload)

    async def _request(
        self,
        method: str,
        url: str,
        *,
        json_body: dict[str, object] | None = None,
        timeout: float = 10.0,
    ) -> httpx.Response:
        headers = self._headers(json_content=json_body is not None)
        if self._http_client is not None:
            return await self._http_client.request(method, url, headers=headers, json=json_body)
        async with httpx.AsyncClient(timeout=timeout) as client:
            return await client.request(method, url, headers=headers, json=json_body)

    async def _send_reply_messages(
        self, reply_token: str, messages: list[dict[str, object]]
    ) -> None:
        payload: dict[str, object] = {"replyToken": reply_token, "messages": messages}
        resp = await self._request(
            "POST", f"{self._api_base_url}/v2/bot/message/reply", json_body=payload
        )
        if resp.status_code == 200:
            return
        if resp.status_code == 400 and "reply token" in resp.text.lower():
            raise ReplyTokenExpiredError(f"LINE reply token rejected: {resp.text}")
        raise ChannelAPIError(f"LINE reply API failed ({resp.status_code}): {resp.text}")

    async def _send_push_messages(
        self, external_user_id: str, messages: list[dict[str, object]]
    ) -> None:
        payload: dict[str, object] = {"to": external_user_id, "messages": messages}
        resp = await self._request(
            "POST", f"{self._api_base_url}/v2/bot/message/push", json_body=payload
        )
        if resp.status_code != 200:
            raise ChannelAPIError(f"LINE push API failed ({resp.status_code}): {resp.text}")

    async def send_reply(self, reply_token: str, text: str) -> None:
        await self._send_reply_messages(
            reply_token, [{"type": "text", "text": text[:LINE_MAX_TEXT_LENGTH]}]
        )

    async def send_push(self, external_user_id: str, text: str) -> None:
        await self._send_push_messages(
            external_user_id, [{"type": "text", "text": text[:LINE_MAX_TEXT_LENGTH]}]
        )

    async def send_audio_reply(
        self, reply_token: str, *, text: str, audio_url: str, duration_ms: int
    ) -> None:
        msgs: list[dict[str, object]] = [
            {"type": "text", "text": text[:LINE_MAX_TEXT_LENGTH]},
            {"type": "audio", "originalContentUrl": audio_url, "duration": max(1000, duration_ms)},
        ]
        await self._send_reply_messages(reply_token, msgs)

    async def send_audio_push(
        self, external_user_id: str, *, text: str, audio_url: str, duration_ms: int
    ) -> None:
        msgs: list[dict[str, object]] = [
            {"type": "text", "text": text[:LINE_MAX_TEXT_LENGTH]},
            {"type": "audio", "originalContentUrl": audio_url, "duration": max(1000, duration_ms)},
        ]
        await self._send_push_messages(external_user_id, msgs)

    async def download_media(
        self,
        *,
        media_id: str | None = None,
        media_url: str | None = None,
        max_bytes: int = 10 * 1024 * 1024,
    ) -> tuple[bytes, str]:
        """Download binary voice clip from LINE Content Data API (`api-data.line.me`)."""
        del media_url
        if not media_id:
            raise ChannelAPIError("LINE audio event missing message media_id")
        url = f"{self._data_api_base_url}/v2/bot/message/{media_id}/content"
        resp = await self._request("GET", url, timeout=20.0)
        if resp.status_code != 200:
            raise ChannelAPIError(
                f"LINE media download failed ({resp.status_code}): {resp.text[:200]}"
            )
        content = resp.content
        if len(content) > max_bytes:
            raise ChannelAPIError(f"LINE media exceeds max_bytes ({max_bytes})")
        mime = resp.headers.get("content-type", "audio/mp4").split(";")[0].strip() or "audio/mp4"
        return content, mime

    async def get_profile(self, external_user_id: str) -> UserProfile:
        try:
            resp = await self._request(
                "GET", f"{self._api_base_url}/v2/bot/profile/{external_user_id}"
            )
            if resp.status_code == 200:
                data = cast(dict[str, object], resp.json())
                name_raw = data.get("displayName")
                name = str(name_raw) if isinstance(name_raw, str) and name_raw.strip() else None
                return UserProfile(external_user_id=external_user_id, display_name=name)
        except Exception as exc:
            logger.warning("line_profile_fetch_failed", user_id=external_user_id, error=str(exc))
        return UserProfile(external_user_id=external_user_id, display_name=None)

    async def show_loading(self, external_user_id: str, seconds: int = 20) -> None:
        clamped = max(5, min(60, (seconds // 5) * 5))
        payload: dict[str, object] = {"chatId": external_user_id, "loadingSeconds": clamped}
        try:
            resp = await self._request(
                "POST", f"{self._api_base_url}/v2/bot/chat/loading/start", json_body=payload
            )
            if resp.status_code >= 400:
                logger.warning(
                    "line_loading_indicator_rejected",
                    status_code=resp.status_code,
                    user_id=external_user_id,
                )
        except Exception as exc:
            logger.warning(
                "line_loading_indicator_failed", user_id=external_user_id, error=str(exc)
            )
