"""Twilio Voice Media Streams security, TwiML builders, and live call transfer."""

import base64
import hashlib
import hmac
import re
from collections.abc import Mapping
from xml.sax.saxutils import escape as xml_escape

import httpx

from app.channels.base import ChannelAPIError, InboundEvent, ReplyTokenExpiredError, UserProfile
from app.channels.phone_tokens import (
    VerifiedPhoneStreamToken,
    sign_phone_stream_token,
    verify_phone_stream_token,
)

__all__ = [
    "TWILIO_API_BASE_URL",
    "PhoneChannelAdapter",
    "TwilioCallTransferClient",
    "VerifiedPhoneStreamToken",
    "build_connect_stream_twiml",
    "build_transfer_twiml",
    "is_valid_e164_phone",
    "sign_phone_stream_token",
    "verify_phone_stream_token",
    "verify_twilio_signature",
]

_E164_RE = re.compile(r"^\+[1-9]\d{6,14}$")
TWILIO_API_BASE_URL = "https://api.twilio.com/2010-04-01"


def is_valid_e164_phone(number: str) -> bool:
    """Return True if `number` is a strict E.164 phone number (e.g. +6621234567)."""
    return bool(_E164_RE.match(number.strip()))


def verify_twilio_signature(
    url: str,
    form_params: Mapping[str, str],
    signature: str,
    auth_token: str,
) -> bool:
    """Verify Twilio `X-Twilio-Signature` header via constant-time HMAC-SHA1."""
    if not url or not signature or not auth_token:
        return False
    payload = url + "".join(f"{k}{form_params[k]}" for k in sorted(form_params.keys()))
    digest = hmac.new(auth_token.encode("utf-8"), payload.encode("utf-8"), hashlib.sha1).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, signature.strip())


def build_connect_stream_twiml(
    *,
    stream_ws_url: str,
    stream_token: str,
    caller_number: str,
    call_sid: str,
) -> str:
    """Build XML-escaped TwiML connecting an inbound call to a bidirectional Media Stream."""
    url_esc = xml_escape(stream_ws_url, {'"': "&quot;"})
    tok_esc = xml_escape(stream_token, {'"': "&quot;"})
    caller_esc = xml_escape(caller_number, {'"': "&quot;"})
    sid_esc = xml_escape(call_sid, {'"': "&quot;"})
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response><Connect>"
        f'<Stream url="{url_esc}">'
        f'<Parameter name="token" value="{tok_esc}" />'
        f'<Parameter name="caller" value="{caller_esc}" />'
        f'<Parameter name="call_sid" value="{sid_esc}" />'
        "</Stream></Connect></Response>"
    )


def build_transfer_twiml(
    *,
    message_th: str,
    handoff_phone_number: str | None = None,
) -> str:
    """Build TwiML speaking a polite Thai message and optionally dialing a human agent."""
    msg_esc = xml_escape(message_th.strip() or "ขออนุญาตโอนสายให้เจ้าหน้าที่ดูแลต่อนะคะ")
    dial_block = ""
    if handoff_phone_number and is_valid_e164_phone(handoff_phone_number):
        num_esc = xml_escape(handoff_phone_number.strip())
        dial_block = f"<Dial>{num_esc}</Dial>"
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<Response><Say language="th-TH">{msg_esc}</Say>{dial_block}</Response>'
    )


class TwilioCallTransferClient:
    """Live call transfer helper updating an active Twilio call with `<Dial>` TwiML."""

    def __init__(
        self,
        *,
        account_sid: str,
        auth_token: str,
        api_base_url: str = TWILIO_API_BASE_URL,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._account_sid = account_sid.strip()
        self._auth_token = auth_token.strip()
        self._api_base = api_base_url.rstrip("/")
        self._http_client = http_client

    async def transfer_call(
        self, call_sid: str, *, handoff_phone_number: str, message_th: str
    ) -> bool:
        """Redirect an active Twilio call to `handoff_phone_number` via REST API."""
        if not (self._account_sid and self._auth_token and call_sid):
            return False
        if not is_valid_e164_phone(handoff_phone_number):
            return False
        twiml = build_transfer_twiml(
            message_th=message_th, handoff_phone_number=handoff_phone_number
        )
        url = f"{self._api_base}/Accounts/{self._account_sid}/Calls/{call_sid}.json"
        auth = (self._account_sid, self._auth_token)
        if self._http_client is not None:
            resp = await self._http_client.post(url, auth=auth, data={"Twiml": twiml})
        else:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(url, auth=auth, data={"Twiml": twiml})
        if resp.status_code >= 400:
            raise ChannelAPIError(f"Twilio transfer failed ({resp.status_code}): {resp.text[:200]}")
        return True


class PhoneChannelAdapter:
    """ChannelAdapter stub for phone channels (voice runs over Media Streams WS)."""

    def verify_signature(self, body: bytes, signature: str, secret: str) -> bool:
        del body, signature, secret
        return False

    def parse_events(self, payload: dict[str, object]) -> list[InboundEvent]:
        del payload
        return []

    async def send_reply(self, reply_token: str, text: str) -> None:
        del reply_token, text
        raise ReplyTokenExpiredError("Phone channel uses live Media Streams, not text replies")

    async def send_push(self, external_user_id: str, text: str) -> None:
        del external_user_id, text

    async def get_profile(self, external_user_id: str) -> UserProfile:
        return UserProfile(external_user_id=external_user_id, display_name=external_user_id)

    async def show_loading(self, external_user_id: str, seconds: int = 20) -> None:
        del external_user_id, seconds
