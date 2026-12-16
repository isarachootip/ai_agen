"""Voice clip validation, S3/MinIO archival, SSRF checks, and signed media URLs."""

import base64
import hashlib
import hmac
import json
import time
from typing import Literal
from urllib.parse import urlparse
from uuid import UUID, uuid4

from app.core.config import Settings
from app.core.storage import ObjectStorage
from app.voice.types import VoiceError

_MIME_NORMALIZATION: dict[str, tuple[str, str]] = {
    "audio/mp4": ("audio/mp4", "m4a"),
    "audio/m4a": ("audio/mp4", "m4a"),
    "audio/x-m4a": ("audio/mp4", "m4a"),
    "audio/aac": ("audio/aac", "aac"),
    "audio/mpeg": ("audio/mpeg", "mp3"),
    "audio/mp3": ("audio/mpeg", "mp3"),
    "audio/ogg": ("audio/ogg", "ogg"),
    "audio/webm": ("audio/webm", "webm"),
    "audio/wav": ("audio/wav", "wav"),
    "audio/x-wav": ("audio/wav", "wav"),
    "audio/wave": ("audio/wav", "wav"),
    "video/mp4": ("audio/mp4", "m4a"),
    "video/webm": ("audio/webm", "webm"),
}

_EXT_TO_MIME: dict[str, str] = {
    "m4a": "audio/mp4",
    "aac": "audio/aac",
    "mp3": "audio/mpeg",
    "ogg": "audio/ogg",
    "webm": "audio/webm",
    "wav": "audio/wav",
}

_ALLOWED_META_MEDIA_SUFFIXES: tuple[str, ...] = (
    "fbcdn.net",
    "fbsbx.com",
    "cdninstagram.com",
    "facebook.com",
    "instagram.com",
)


def normalize_audio_mime(mime_type: str) -> tuple[str, str]:
    """Normalize an inbound audio MIME type and return `(mime_type, file_ext)`."""
    base = mime_type.split(";")[0].strip().lower()
    if base not in _MIME_NORMALIZATION:
        raise VoiceError(f"Unsupported audio MIME type: {mime_type}")
    return _MIME_NORMALIZATION[base]


def guess_mime_from_storage_key(storage_key: str) -> str:
    """Infer audio Content-Type from the file extension of a stored voice object key."""
    ext = storage_key.rsplit(".", 1)[-1].lower() if "." in storage_key else ""
    return _EXT_TO_MIME.get(ext, "audio/wav")


def validate_audio_clip(
    data: bytes,
    mime_type: str,
    *,
    max_bytes: int,
    duration_ms: int | None = None,
    max_duration_ms: int = 120_000,
) -> tuple[str, str]:
    """Validate audio payload size, duration, and MIME type; return `(mime, ext)`."""
    if not data:
        raise VoiceError("Audio payload is empty")
    if len(data) > max_bytes:
        raise VoiceError(f"Audio payload exceeds maximum allowed size ({max_bytes} bytes)")
    if duration_ms is not None and duration_ms > max_duration_ms:
        raise VoiceError(f"Audio duration exceeds maximum allowed ({max_duration_ms} ms)")
    return normalize_audio_mime(mime_type)


def is_safe_meta_media_url(url: str) -> bool:
    """Verify a Meta attachment URL uses HTTPS and points to an allowlisted Meta CDN host."""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower().rstrip(".")
    return any(
        host == suffix or host.endswith(f".{suffix}")
        for suffix in _ALLOWED_META_MEDIA_SUFFIXES
    )


def build_voice_storage_key(
    tenant_id: UUID, conversation_id: UUID, *, direction: Literal["in", "out"], ext: str
) -> str:
    """Build a tenant-scoped object storage key for inbound or outbound voice notes."""
    clean_ext = ext.strip().lstrip(".").lower() or "wav"
    return f"voice/{tenant_id}/{conversation_id}/{direction}_{uuid4().hex}.{clean_ext}"


async def store_voice_clip(
    storage: ObjectStorage, *, tenant_id: UUID, conversation_id: UUID,
    direction: Literal["in", "out"], data: bytes, mime_type: str, ext: str,
) -> str:
    """Persist voice bytes in S3/MinIO under the tenant's voice prefix."""
    key = build_voice_storage_key(tenant_id, conversation_id, direction=direction, ext=ext)
    await storage.upload_bytes(key, data, content_type=mime_type)
    return key


def _signing_secret(settings: Settings) -> bytes:
    raw = (settings.fernet_key or settings.dev_jwt_secret or "dev-voice-media-secret").strip()
    return hashlib.sha256(f"voice-media:{raw}".encode()).digest()


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode((encoded + padding).encode("ascii"))


def sign_voice_media_token(
    storage_key: str,
    *,
    mime_type: str,
    settings: Settings,
    ttl_seconds: int | None = None,
    now_ts: int | None = None,
) -> str:
    """Create an expiring HMAC-SHA256 token scoped strictly to one voice storage key."""
    if not storage_key.startswith("voice/"):
        raise ValueError("Voice media token can only sign objects under the voice/ prefix")
    ttl = ttl_seconds if ttl_seconds is not None else settings.voice_media_url_ttl_seconds
    exp = (now_ts if now_ts is not None else int(time.time())) + ttl
    payload_bytes = json.dumps(
        {"k": storage_key, "m": mime_type, "exp": exp},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    body = _b64url_encode(payload_bytes)
    sig = hmac.new(_signing_secret(settings), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64url_encode(sig)}"


def verify_voice_media_token(
    token: str,
    *,
    settings: Settings,
    now_ts: int | None = None,
) -> tuple[str, str]:
    """Verify a signed voice media token and return `(storage_key, mime_type)`."""
    if "." not in token:
        raise ValueError("Malformed voice media token")
    body, provided_sig = token.split(".", 1)
    expected_sig = _b64url_encode(
        hmac.new(_signing_secret(settings), body.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(expected_sig, provided_sig):
        raise ValueError("Invalid voice media token signature")
    try:
        payload = json.loads(_b64url_decode(body).decode("utf-8"))
    except Exception as exc:
        raise ValueError("Corrupted voice media token payload") from exc
    if not isinstance(payload, dict):
        raise ValueError("Invalid voice media token structure")

    storage_key = str(payload.get("k", ""))
    mime_type = str(payload.get("m", ""))
    exp_raw = payload.get("exp")
    if not storage_key.startswith("voice/") or not mime_type or not isinstance(exp_raw, int):
        raise ValueError("Incomplete voice media token claims")
    current_ts = now_ts if now_ts is not None else int(time.time())
    if current_ts > exp_raw:
        raise ValueError("Voice media token has expired")
    return storage_key, mime_type


def build_public_voice_url(
    storage_key: str,
    *,
    mime_type: str | None = None,
    settings: Settings,
) -> str:
    """Generate a public signed streaming URL for LINE, Meta, Web Widget, and Dashboard Inbox."""
    resolved_mime = mime_type or guess_mime_from_storage_key(storage_key)
    token = sign_voice_media_token(storage_key, mime_type=resolved_mime, settings=settings)
    return f"{settings.public_api_base_url.rstrip('/')}/media/voice/{token}"
