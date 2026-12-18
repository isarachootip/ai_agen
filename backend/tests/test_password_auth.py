"""Tests for built-in email + password hashing, signup, login, and production JWT auth."""

from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.core.crypto import generate_fernet_key
from app.core.passwords import hash_password, validate_password, verify_password
from app.core.security import create_access_token, decode_bearer_token
from app.main import create_app


def test_password_hashing_and_validation() -> None:
    """Passwords hash with unique salts, verify correctly, and reject weak inputs."""
    with pytest.raises(ValueError, match="8"):
        validate_password("short7")

    with pytest.raises(ValueError, match=r"blank|8"):
        validate_password("        ")

    hashed_a = hash_password("MySecurePass123!")
    hashed_b = hash_password("MySecurePass123!")
    assert hashed_a != hashed_b
    assert hashed_a.startswith("scrypt$")
    assert verify_password("MySecurePass123!", hashed_a) is True
    assert verify_password("WrongPassword123!", hashed_a) is False
    assert verify_password("MySecurePass123!", "invalid-hash-format") is False


def test_production_readiness_accepts_jwt_secret_without_supabase() -> None:
    """Production accepts strong JWT_SECRET for built-in auth without Supabase JWKS."""
    Settings(
        app_env="production",
        fernet_key=generate_fernet_key(),
        jwt_secret="super-secret-production-jwt-signing-key-2026",
        cors_origins="https://tamdiagent.tamadee.online",
    ).validate_production_readiness()

    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        Settings(
            app_env="production",
            fernet_key=generate_fernet_key(),
            jwt_secret="",
            supabase_jwks_url="",
            cors_origins="https://tamdiagent.tamadee.online",
        ).validate_production_readiness()


def test_production_jwt_issue_and_verify_roundtrip() -> None:
    """Built-in HS256 JWT tokens sign and verify cleanly in production mode."""
    cfg = Settings(
        app_env="production",
        fernet_key=generate_fernet_key(),
        jwt_secret="prod-jwt-secret-key-at-least-32-chars-long",
        supabase_jwks_url="",
        cors_origins="https://tamdiagent.tamadee.online",
    )
    uid = UUID("11111111-2222-3333-4444-555555555555")
    token = create_access_token(cfg, user_id=uid, email="owner@tamadee.online")
    claims = decode_bearer_token(token, cfg)
    assert claims["sub"] == str(uid)
    assert claims["email"] == "owner@tamadee.online"


@pytest.mark.usefixtures("clean_database")
async def test_production_signup_login_and_me_with_password_auth(
    test_settings: Settings,
) -> None:
    """Built-in email + password signup and login work in production mode with FORCE RLS."""
    prod_cfg = test_settings.model_copy(
        update={
            "app_env": "production",
            "fernet_key": generate_fernet_key(),
            "jwt_secret": "prod-jwt-secret-key-at-least-32-chars-long",
            "supabase_jwks_url": "",
            "cors_origins": "https://tamdiagent.tamadee.online",
        }
    )
    app = create_app(prod_cfg)

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        # 1. Production signup requires a password
        r_no_pw = await client.post(
            "/signup",
            json={"shop_name": "ร้านไม่มีรหัส", "email": "nopw@shop.th"},
        )
        assert r_no_pw.status_code == 422

        # 2. Production signup with short password rejected
        r_short = await client.post(
            "/signup",
            json={"shop_name": "ร้านรหัสสั้น", "email": "short@shop.th", "password": "123"},
        )
        assert r_short.status_code == 422

        # 3. Valid production signup returns a signed JWT and persists password hash
        r_signup = await client.post(
            "/signup",
            json={
                "shop_name": "ร้านทำดีออนไลน์",
                "email": "Owner@Tamadee.Online",
                "password": "StrongPassword#2026",
            },
        )
        assert r_signup.status_code == 201
        signup_data = r_signup.json()
        assert signup_data["access_token"]
        assert signup_data["email"] == "owner@tamadee.online"
        tenant_id = UUID(signup_data["tenant_id"])

        # 4. Dev login remains strictly forbidden in production
        r_dev = await client.post("/auth/dev-login", json={"email": "owner@tamadee.online"})
        assert r_dev.status_code == 403

        # 5. Password login succeeds (case-insensitive email) and returns working Bearer JWT
        r_login = await client.post(
            "/auth/login",
            json={"email": "OWNER@tamadee.online", "password": "StrongPassword#2026"},
        )
        assert r_login.status_code == 200
        login_data = r_login.json()
        assert login_data["tenant_id"] == str(tenant_id)
        assert login_data["access_token"]

        # 6. Returned JWT authenticates /me under production config + FORCE RLS
        r_me = await client.get(
            "/me",
            headers={"Authorization": f"Bearer {login_data['access_token']}"},
        )
        assert r_me.status_code == 200
        assert r_me.json()["shop_name"] == "ร้านทำดีออนไลน์"

        # 7. Wrong password and unknown email both return 401 with identical error detail
        r_wrong = await client.post(
            "/auth/login",
            json={"email": "owner@tamadee.online", "password": "WrongPassword!"},
        )
        r_unknown = await client.post(
            "/auth/login",
            json={"email": "nobody@tamadee.online", "password": "StrongPassword#2026"},
        )
        assert r_wrong.status_code == 401
        assert r_unknown.status_code == 401
        assert r_wrong.json()["detail"] == r_unknown.json()["detail"]


@pytest.mark.usefixtures("clean_database")
async def test_passwordless_user_cannot_login_with_password(
    test_settings: Settings,
) -> None:
    """Users created without a password (e.g. legacy dev signup) are rejected by /auth/login."""
    cfg = test_settings.model_copy(update={"fernet_key": generate_fernet_key()})
    app = create_app(cfg)

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        r_signup = await client.post(
            "/signup",
            json={"shop_name": "Legacy Shop", "email": "legacy@shop.th"},
        )
        assert r_signup.status_code == 201

        r_login = await client.post(
            "/auth/login",
            json={"email": "legacy@shop.th", "password": "AnyPassword123"},
        )
        assert r_login.status_code == 401
