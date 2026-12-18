"""Add password_hash column to users and SECURITY DEFINER credentials lookup under RLS.

Revision ID: 0012_user_password_hash
Revises: 0011_phone_channel_support
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012_user_password_hash"
down_revision: str | None = "0011_phone_channel_support"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("password_hash", sa.String(length=255), nullable=True))

    op.execute(
        """
        CREATE OR REPLACE FUNCTION resolve_user_credentials_by_email(p_email text)
        RETURNS TABLE(user_id uuid, tenant_id uuid, role text, password_hash text)
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = public
        AS $$
            SELECT u.id, u.tenant_id, u.role::text, u.password_hash::text
            FROM users u
            WHERE lower(u.email) = lower(p_email)
            LIMIT 1;
        $$
        """
    )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
                GRANT EXECUTE ON FUNCTION resolve_user_credentials_by_email(text) TO app_user;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS resolve_user_credentials_by_email(text)")
    op.drop_column("users", "password_hash")
