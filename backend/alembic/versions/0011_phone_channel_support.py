"""Allow 'phone' channel type in channels.type check constraint for Telephony/SIP.

Revision ID: 0011_phone_channel_support
Revises: 0010_realtime_voice_sessions
Create Date: 2026-12-16
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011_phone_channel_support"
down_revision: str | None = "0010_realtime_voice_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_channels_type_valid", "channels", type_="check")
    op.create_check_constraint(
        "ck_channels_type_valid",
        "channels",
        "type IN ('line','facebook','instagram','web','phone')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_channels_type_valid", "channels", type_="check")
    op.create_check_constraint(
        "ck_channels_type_valid",
        "channels",
        "type IN ('line','facebook','instagram','web')",
    )
