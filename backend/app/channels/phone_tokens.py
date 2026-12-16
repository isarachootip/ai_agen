"""Short-lived HMAC-SHA256 tokens authorizing Twilio Media Stream WebSockets."""

import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from uuid import UUID

from app.core.config import Settings


@dataclass(frozen=True)
class VerifiedPhoneStreamToken:
    """Authenticated stream metadata extracted from a short-lived HMAC stream token."""

    tenant_id: UUID
    channel_id: UUID
    call_sid: str
    caller_number: str


def _stream_signing_secret(settings: Settings) -> bytes:
    raw = (settings.fernet_key or settings.dev_jwt_secret or "dev-phone-stream-secret").strip()
    return hashlib.sha256(f"phone-stream:{raw}".encode()).digest()


def _b64url_enc(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_dec(encoded: str) -> bytes:
    return base64.urlsafe_b64decode((encoded + "=" * (-len(encoded) % 4)).encode("ascii"))


def sign_phone_stream_token(
    *,
    tenant_id: UUID,
    channel_id: UUID,
    call_sid: str,
    caller_number: str,
    settings: Settings,
    ttl_seconds: int = 120,
    now_ts: int | None = None,
) -> str:
    """Create a short-lived HMAC-SHA256 token authorizing one Twilio Media Stream connection."""
    exp = (now_ts if now_ts is not None else int(time.time())) + ttl_seconds
    body_bytes = json.dumps(
        {
            "t": str(tenant_id),
            "c": str(channel_id),
            "s": call_sid,
            "f": caller_number,
            "exp": exp,
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    body = _b64url_enc(body_bytes)
    sig = hmac.new(_stream_signing_secret(settings), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64url_enc(sig)}"


def verify_phone_stream_token(
    token: str,
    *,
    expected_channel_id: UUID,
    settings: Settings,
    now_ts: int | None = None,
) -> VerifiedPhoneStreamToken:
    """Verify HMAC signature, channel match, and TTL on an inbound Twilio stream token."""
    if "." not in token:
        raise ValueError("Malformed phone stream token")
    body, provided = token.split(".", 1)
    expected = _b64url_enc(
        hmac.new(_stream_signing_secret(settings), body.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(expected, provided):
        raise ValueError("Invalid phone stream token signature")
    data = json.loads(_b64url_dec(body).decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid phone stream token payload")
    exp_raw = data.get("exp")
    current_ts = now_ts if now_ts is not None else int(time.time())
    if not isinstance(exp_raw, int) or current_ts > exp_raw:
        raise ValueError("Phone stream token has expired")
    ch_id = UUID(str(data["c"]))
    if ch_id != expected_channel_id:
        raise ValueError("Phone stream token channel mismatch")
    return VerifiedPhoneStreamToken(
        tenant_id=UUID(str(data["t"])),
        channel_id=ch_id,
        call_sid=str(data.get("s", "")),
        caller_number=str(data.get("f", "")),
    )
