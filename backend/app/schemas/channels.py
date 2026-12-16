"""Pydantic v2 schemas for multi-channel management (LINE, Facebook, Instagram, Web)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

ChannelType = Literal["line", "facebook", "instagram", "web", "phone"]


class CreateChannelRequest(BaseModel):
    """Unified payload to connect LINE, Meta, Web Widget, or Phone/SIP Voicebot."""

    type: ChannelType = "line"
    name: str = Field(min_length=1, max_length=255)
    # LINE / Meta access token (optional for web/phone)
    channel_access_token: str | None = Field(default=None, max_length=2000)
    page_access_token: str | None = Field(default=None, max_length=2000)
    # LINE Channel Secret, Meta App Secret, or Twilio Auth Token
    webhook_secret: str | None = Field(default=None, max_length=255)
    # Meta webhook hub.verify_token (optional; defaults to webhook_secret if omitted)
    verify_token: str | None = Field(default=None, max_length=255)
    # Web widget customization & origin allowlist
    allowed_origins: list[str] = Field(default_factory=list, max_length=20)
    accent_color: str = Field(default="#0f766e", max_length=32)
    # Phone / SIP (Twilio Voice Media Streams) settings
    phone_number: str | None = Field(default=None, max_length=32)
    twilio_account_sid: str | None = Field(default=None, max_length=64)
    handoff_phone_number: str | None = Field(default=None, max_length=32)


class ChannelResponse(BaseModel):
    """Sanitized channel record returned to the dashboard (secrets never exposed)."""

    id: UUID
    type: ChannelType
    name: str
    active: bool
    webhook_url: str
    embed_snippet: str | None = None
    created_at: datetime


class ChannelListResponse(BaseModel):
    """Collection wrapper for tenant messaging channels."""

    items: list[ChannelResponse]


class ChannelTestResponse(BaseModel):
    """Result of probing a channel's live API credentials or widget configuration."""

    ok: bool
    bot_name: str | None = None
    basic_id: str | None = None
    error: str | None = None
