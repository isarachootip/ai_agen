"""Add realtime_voice_enabled on bot_settings and RLS-enforced voice_sessions table.

Revision ID: 0010_realtime_voice_sessions
Revises: 0009_voice_note_support
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_realtime_voice_sessions"
down_revision: str | None = "0009_voice_note_support"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CURRENT_TENANT_EXPR = "NULLIF(current_setting('app.tenant_id', true), '')::uuid"


def upgrade() -> None:
    op.add_column(
        "bot_settings",
        sa.Column(
            "realtime_voice_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )

    op.create_table(
        "voice_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "channel_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("channels.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "conversation_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("conversations.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column(
            "status", sa.String(length=32), nullable=False, server_default=sa.text("'active'")
        ),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=False),
        sa.Column(
            "voice_name", sa.String(length=64), nullable=False, server_default=sa.text("'Kore'")
        ),
        sa.Column("external_caller_id", sa.String(length=255), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_seconds", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("turn_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "handoff_triggered",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.CheckConstraint(
            "source IN ('web_live', 'playground_live', 'phone')",
            name="ck_voice_sessions_source_valid",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'ended', 'handoff', 'failed')",
            name="ck_voice_sessions_status_valid",
        ),
    )
    op.create_index("ix_voice_sessions_tenant_id", "voice_sessions", ["tenant_id"])
    op.create_index("ix_voice_sessions_started_at", "voice_sessions", ["started_at"])

    op.execute("ALTER TABLE voice_sessions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE voice_sessions FORCE ROW LEVEL SECURITY")
    op.execute(
        f"""
        CREATE POLICY tenant_isolation ON voice_sessions
            USING (tenant_id = {CURRENT_TENANT_EXPR})
            WITH CHECK (tenant_id = {CURRENT_TENANT_EXPR})
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
                GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE voice_sessions TO app_user;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON voice_sessions")
    op.drop_index("ix_voice_sessions_started_at", table_name="voice_sessions")
    op.drop_index("ix_voice_sessions_tenant_id", table_name="voice_sessions")
    op.drop_table("voice_sessions")
    op.drop_column("bot_settings", "realtime_voice_enabled")
