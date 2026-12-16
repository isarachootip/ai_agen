"""Pydantic v2 schemas for the public embeddable Web Chat Widget API."""

from uuid import UUID

from pydantic import BaseModel, Field


class WidgetConfigResponse(BaseModel):
    """Public visual configuration returned to the embedded browser widget."""

    channel_id: UUID
    shop_name: str
    greeting: str
    accent_color: str
    voice_enabled: bool = True
    realtime_voice_enabled: bool = False


class WidgetSendRequest(BaseModel):
    """Inbound visitor chat message from an embedded web widget."""

    visitor_id: str = Field(min_length=3, max_length=128)
    text: str = Field(min_length=1, max_length=2000)
    customer_name: str | None = Field(default=None, max_length=120)


class WidgetSendResponse(BaseModel):
    """Synchronous chat reply emitted back to the embedded widget."""

    conversation_id: UUID | None
    action: str
    reply: str | None
    handoff: bool
    transcript: str | None = None
    audio_url: str | None = None
    audio_duration_ms: int | None = None


class WidgetMessageItem(BaseModel):
    """Single message row displayed inside the visitor's chat bubble."""

    id: UUID
    role: str
    content: str
    media_type: str | None = None
    audio_url: str | None = None
    media_duration_ms: int | None = None


class WidgetMessagesResponse(BaseModel):
    """Ordered conversation history polled by the browser widget."""

    conversation_id: UUID | None
    mode: str
    items: list[WidgetMessageItem]
