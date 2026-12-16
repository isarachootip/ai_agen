"""LINE Messaging API signature verification and webhook payload parsing."""

import base64
import hashlib
import hmac

from app.channels.base import InboundEvent, MessageType


def verify_line_signature(body: bytes, signature: str, secret: str) -> bool:
    """Verify LINE X-Line-Signature header via constant-time HMAC-SHA256."""
    if not secret or not signature:
        return False
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, signature.strip())


def parse_line_events(payload: dict[str, object]) -> list[InboundEvent]:
    """Parse LINE Messaging API webhook payload into normalized InboundEvent list."""
    raw_events = payload.get("events")
    if not isinstance(raw_events, list):
        return []

    parsed: list[InboundEvent] = []
    for raw in raw_events:
        if not isinstance(raw, dict) or raw.get("type") != "message":
            continue
        source = raw.get("source")
        message = raw.get("message")
        if not isinstance(source, dict) or not isinstance(message, dict):
            continue

        user_id = source.get("userId")
        if not isinstance(user_id, str) or not user_id.strip():
            continue

        raw_event_id = raw.get("webhookEventId") or message.get("id")
        if not isinstance(raw_event_id, str) or not raw_event_id.strip():
            continue

        raw_msg_type = str(message.get("type", ""))
        msg_type: MessageType
        text_content: str | None = None
        media_id: str | None = None
        media_duration_ms: int | None = None

        if raw_msg_type == "text":
            msg_type = "text"
            raw_text = message.get("text")
            text_content = str(raw_text) if raw_text is not None else ""
        elif raw_msg_type == "audio":
            msg_type = "audio"
            raw_mid = message.get("id")
            media_id = (
                str(raw_mid).strip() if isinstance(raw_mid, str) and raw_mid.strip() else None
            )
            raw_dur = message.get("duration")
            media_duration_ms = int(raw_dur) if isinstance(raw_dur, (int, float)) else None
        elif raw_msg_type == "image":
            msg_type = "image"
        elif raw_msg_type == "sticker":
            msg_type = "sticker"
        else:
            msg_type = "unsupported"

        reply_token_raw = raw.get("replyToken")
        reply_token = str(reply_token_raw) if isinstance(reply_token_raw, str) else None
        ts_raw = raw.get("timestamp", 0)
        timestamp_ms = int(ts_raw) if isinstance(ts_raw, (int, float)) else 0

        parsed.append(
            InboundEvent(
                event_id=raw_event_id,
                external_user_id=user_id,
                message_type=msg_type,
                text=text_content,
                reply_token=reply_token,
                timestamp_ms=timestamp_ms,
                media_id=media_id,
                media_mime_type="audio/mp4" if msg_type == "audio" else None,
                media_duration_ms=media_duration_ms,
            )
        )
    return parsed
