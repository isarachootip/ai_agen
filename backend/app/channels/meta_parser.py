"""Meta Messenger & Instagram DM signature verification and webhook payload parsing."""

import hashlib
import hmac

from app.channels.base import InboundEvent, MessageType


def verify_meta_signature(body: bytes, signature: str, secret: str) -> bool:
    """Verify Meta X-Hub-Signature-256 (`sha256=<hex>`) in constant time."""
    if not signature or not secret:
        return False
    cleaned = signature.strip()
    if not cleaned.startswith("sha256="):
        return False
    provided_hex = cleaned[7:].lower()
    expected_hex = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected_hex, provided_hex)


def _extract_attachment(message_obj: dict[str, object]) -> tuple[MessageType, str | None]:
    if message_obj.get("sticker_id") is not None:
        return "sticker", None
    attachments = message_obj.get("attachments")
    if isinstance(attachments, list):
        for att in attachments:
            if not isinstance(att, dict):
                continue
            att_type = str(att.get("type", "")).lower()
            if att_type == "audio":
                payload_obj = att.get("payload")
                url = (
                    str(payload_obj.get("url", "")).strip() or None
                    if isinstance(payload_obj, dict)
                    else None
                )
                return "audio", url
            if att_type == "image":
                return "image", None
            if att_type == "sticker":
                return "sticker", None
    return "unsupported", None


def parse_meta_events(payload: dict[str, object]) -> list[InboundEvent]:
    """Parse Meta Messenger / Instagram DM webhook JSON into normalized InboundEvents.

    Echo events (`message.is_echo == true`) are strictly skipped so the bot never loops.
    """
    entries = payload.get("entry")
    if not isinstance(entries, list):
        return []

    events: list[InboundEvent] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        messaging_list = entry.get("messaging")
        if not isinstance(messaging_list, list):
            continue

        for item in messaging_list:
            if not isinstance(item, dict):
                continue
            sender = item.get("sender")
            msg = item.get("message")
            if not isinstance(sender, dict) or not isinstance(msg, dict):
                continue
            if bool(msg.get("is_echo", False)):
                continue

            sender_id = str(sender.get("id", "")).strip()
            mid = str(msg.get("mid", "")).strip()
            if not sender_id or not mid:
                continue

            ts_raw = item.get("timestamp", 0)
            ts_ms = int(ts_raw) if isinstance(ts_raw, (int, float)) else 0
            text_raw = msg.get("text")
            if isinstance(text_raw, str) and text_raw.strip():
                msg_type: MessageType = "text"
                text_val: str | None = text_raw.strip()
                media_url: str | None = None
            else:
                msg_type, media_url = _extract_attachment(msg)
                text_val = None

            events.append(
                InboundEvent(
                    event_id=mid,
                    external_user_id=sender_id,
                    message_type=msg_type,
                    text=text_val,
                    reply_token=None,
                    timestamp_ms=ts_ms,
                    media_url=media_url,
                    media_mime_type="audio/mp4" if msg_type == "audio" else None,
                )
            )
    return events
