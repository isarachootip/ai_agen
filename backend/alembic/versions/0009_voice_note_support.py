"""Add voice note settings on bot_settings and audio media fields on messages.

Revision ID: 0009_voice_note_support
Revises: 0008_super_admin_metrics
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_voice_note_support"
down_revision: str | None = "0008_super_admin_metrics"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "bot_settings",
        sa.Column(
            "voice_reply_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "bot_settings",
        sa.Column(
            "voice_name",
            sa.String(length=64),
            nullable=False,
            server_default=sa.text("'Kore'"),
        ),
    )

    op.add_column(
        "messages",
        sa.Column("media_type", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "messages",
        sa.Column("media_storage_key", sa.String(length=512), nullable=True),
    )
    op.add_column(
        "messages",
        sa.Column("media_duration_ms", sa.Integer(), nullable=True),
    )
    op.create_check_constraint(
        "ck_messages_media_type_valid",
        "messages",
        "media_type IS NULL OR media_type IN ('audio', 'image')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_messages_media_type_valid", "messages", type_="check")
    op.drop_column("messages", "media_duration_ms")
    op.drop_column("messages", "media_storage_key")
    op.drop_column("messages", "media_type")
    op.drop_column("bot_settings", "voice_name")
    op.drop_column("bot_settings", "voice_reply_enabled")
