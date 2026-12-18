"""Tenant self-serve signup, password login, and local dev login service."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.passwords import hash_password, verify_password
from app.core.security import UserRole, create_access_token, create_dev_access_token
from app.core.tenant_context import (
    resolve_user_by_email,
    resolve_user_credentials_by_email,
    tenant_scoped_session,
)
from app.models.tenant import BotSetting, Subscription, Tenant, User
from app.schemas.auth import AuthTokenResponse
from app.services.auth_profile import get_me_summary

TRIAL_DURATION_DAYS = 7
INVALID_CREDENTIALS_MSG = "อีเมลหรือรหัสผ่านไม่ถูกต้อง"

__all__ = [
    "EmailAlreadyRegisteredError",
    "InvalidCredentialsError",
    "UserNotFoundError",
    "dev_login_by_email",
    "get_me_summary",
    "login_with_password",
    "signup_shop",
]


class EmailAlreadyRegisteredError(ValueError):
    """Raised when signup attempts to register an already existing email."""


class UserNotFoundError(LookupError):
    """Raised when dev login cannot locate a registered user by email."""


class InvalidCredentialsError(PermissionError):
    """Raised when email/password authentication fails."""


def _normalize_email(email: str) -> str:
    cleaned = email.strip().lower()
    if "@" not in cleaned or "." not in cleaned.split("@")[-1]:
        raise ValueError("Invalid email address format")
    return cleaned


def _issue_access_token(settings: Settings, *, user_id: UUID, email: str) -> str | None:
    if not settings.supabase_jwks_url and settings.effective_jwt_secret():
        return create_access_token(settings, user_id=user_id, email=email)
    return None


async def signup_shop(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    shop_name: str,
    email: str,
    password: str | None = None,
    user_id: UUID | None = None,
    now: datetime | None = None,
) -> AuthTokenResponse:
    """Create a 7-day trial tenant, default bot settings, subscription, and owner user."""
    cleaned_shop = shop_name.strip()
    if not cleaned_shop:
        raise ValueError("Shop name must not be blank")
    cleaned_email = _normalize_email(email)

    password_hash: str | None = None
    if password is not None:
        password_hash = hash_password(password)
    elif settings.app_env in {"staging", "production"} and not settings.supabase_jwks_url:
        raise ValueError("กรุณากำหนดรหัสผ่านอย่างน้อย 8 ตัวอักษร")

    async with session_factory() as lookup_session, lookup_session.begin():
        if await resolve_user_by_email(lookup_session, cleaned_email) is not None:
            raise EmailAlreadyRegisteredError("อีเมลนี้ถูกใช้งานแล้ว")

    ts = now or datetime.now(UTC)
    trial_ends = ts + timedelta(days=TRIAL_DURATION_DAYS)
    tenant_id = uuid4()
    owner_id = user_id or uuid4()

    async with tenant_scoped_session(session_factory, tenant_id) as session:
        session.add(
            Tenant(
                id=tenant_id, name=cleaned_shop, plan="trial",
                status="trial", trial_ends_at=trial_ends,
            )
        )
        await session.flush()
        session.add(
            User(
                id=owner_id, tenant_id=tenant_id, email=cleaned_email,
                password_hash=password_hash, role="owner", is_super_admin=False,
            )
        )
        session.add(BotSetting(tenant_id=tenant_id, shop_name=cleaned_shop))
        session.add(
            Subscription(
                tenant_id=tenant_id, plan="trial", status="trialing",
                current_period_end=trial_ends,
            )
        )

    return AuthTokenResponse(
        access_token=_issue_access_token(settings, user_id=owner_id, email=cleaned_email),
        user_id=owner_id,
        tenant_id=tenant_id,
        email=cleaned_email,
        role="owner",
        shop_name=cleaned_shop,
        trial_ends_at=trial_ends,
    )


async def login_with_password(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    email: str,
    password: str,
) -> AuthTokenResponse:
    """Authenticate a registered user by email and password and return a signed JWT."""
    if settings.supabase_jwks_url:
        raise PermissionError("Password login is disabled when Supabase Auth is active")
    if not settings.effective_jwt_secret():
        raise PermissionError("JWT_SECRET must be configured for password login")

    cleaned_email = _normalize_email(email)
    async with session_factory() as lookup_session, lookup_session.begin():
        resolved = await resolve_user_credentials_by_email(lookup_session, cleaned_email)

    if resolved is None:
        verify_password(password, None)
        raise InvalidCredentialsError(INVALID_CREDENTIALS_MSG)

    user_id, tenant_id, role_str, stored_hash = resolved
    if not verify_password(password, stored_hash):
        raise InvalidCredentialsError(INVALID_CREDENTIALS_MSG)

    async with tenant_scoped_session(session_factory, tenant_id) as session:
        tenant = (
            await session.execute(select(Tenant).where(Tenant.id == tenant_id))
        ).scalar_one()
        shop_name, trial_ends = tenant.name, tenant.trial_ends_at

    role_val: UserRole = role_str  # type: ignore[assignment]
    return AuthTokenResponse(
        access_token=create_access_token(settings, user_id=user_id, email=cleaned_email),
        user_id=user_id,
        tenant_id=tenant_id,
        email=cleaned_email,
        role=role_val,
        shop_name=shop_name,
        trial_ends_at=trial_ends,
    )


async def dev_login_by_email(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    *,
    email: str,
) -> AuthTokenResponse:
    """Authenticate a local dev/test user by email and return a signed Dev JWT."""
    if settings.app_env not in {"development", "test"} or settings.supabase_jwks_url:
        raise PermissionError("Dev login is disabled when Supabase Auth or production is active")

    cleaned_email = _normalize_email(email)
    async with session_factory() as lookup_session, lookup_session.begin():
        resolved = await resolve_user_by_email(lookup_session, cleaned_email)
    if resolved is None:
        raise UserNotFoundError("User not found")

    user_id, tenant_id, role_str = resolved
    async with tenant_scoped_session(session_factory, tenant_id) as session:
        tenant = (
            await session.execute(select(Tenant).where(Tenant.id == tenant_id))
        ).scalar_one()
        shop_name, trial_ends = tenant.name, tenant.trial_ends_at

    role_val: UserRole = role_str  # type: ignore[assignment]
    return AuthTokenResponse(
        access_token=create_dev_access_token(settings, user_id=user_id, email=cleaned_email),
        user_id=user_id,
        tenant_id=tenant_id,
        email=cleaned_email,
        role=role_val,
        shop_name=shop_name,
        trial_ends_at=trial_ends,
    )
