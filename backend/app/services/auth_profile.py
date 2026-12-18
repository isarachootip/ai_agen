"""Authenticated dashboard profile (/me) summary service."""

import math
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.plans import get_plan_config
from app.core.security import AuthContext
from app.core.tenant_context import tenant_scoped_session
from app.models.operations import Notification
from app.models.tenant import Tenant, UsageMonthly
from app.schemas.auth import MeResponse
from app.services.quota import current_usage_month


def _compute_trial_days_remaining(trial_ends_at: datetime | None, *, now: datetime) -> int:
    if trial_ends_at is None:
        return 0
    end = trial_ends_at if trial_ends_at.tzinfo is not None else trial_ends_at.replace(tzinfo=UTC)
    seconds_left = (end - now).total_seconds()
    return 0 if seconds_left <= 0 else math.ceil(seconds_left / 86_400)


async def get_me_summary(
    session_factory: async_sessionmaker[AsyncSession],
    auth: AuthContext,
    *,
    now: datetime | None = None,
) -> MeResponse:
    """Load the caller's tenant profile, trial countdown, quota usage, and unread alerts."""
    ts = now or datetime.now(UTC)
    month = current_usage_month(ts)

    async with tenant_scoped_session(session_factory, auth.tenant_id) as session:
        tenant = (
            await session.execute(select(Tenant).where(Tenant.id == auth.tenant_id))
        ).scalar_one()
        usage = (
            await session.execute(
                select(UsageMonthly).where(
                    UsageMonthly.tenant_id == auth.tenant_id, UsageMonthly.month == month
                )
            )
        ).scalar_one_or_none()
        unread_count = int(
            (
                await session.execute(
                    select(func.count(Notification.id)).where(
                        Notification.tenant_id == auth.tenant_id, Notification.read_at.is_(None)
                    )
                )
            ).scalar_one()
        )

    plan = get_plan_config(tenant.plan)
    return MeResponse(
        user_id=auth.user_id, tenant_id=auth.tenant_id, email=auth.email,
        role=auth.role, is_super_admin=auth.is_super_admin, shop_name=tenant.name,
        plan=tenant.plan, status=tenant.status, trial_ends_at=tenant.trial_ends_at,
        trial_days_remaining=_compute_trial_days_remaining(tenant.trial_ends_at, now=ts),
        used_messages=usage.message_count if usage is not None else 0,
        limit_messages=plan.monthly_messages, max_channels=plan.max_channels,
        max_documents=plan.max_documents, unread_notifications=unread_count,
    )
