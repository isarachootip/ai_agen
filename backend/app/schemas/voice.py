"""Pydantic v2 schemas for real-time voicebot session logs."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

VoiceSessionSource = Literal["web_live", "playground_live", "phone"]
VoiceSessionStatus = Literal["active", "ended", "handoff", "failed"]


class VoiceSessionItemResponse(BaseModel):
    """Single real-time voice call telemetry record."""

    id: UUID
    channel_id: UUID | None
    conversation_id: UUID | None
    source: str
    status: str
    provider: str
    model: str
    voice_name: str
    external_caller_id: str | None
    started_at: datetime
    ended_at: datetime | None
    duration_seconds: int
    turn_count: int
    handoff_triggered: bool


class VoiceSessionListResponse(BaseModel):
    """Recent live voice sessions for the tenant."""

    items: list[VoiceSessionItemResponse]
