from datetime import UTC, datetime, timedelta

import jwt
import pytest
from httpx2 import AsyncClient, Response
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import RefreshToken
from app.core.config import Settings
from app.core.security import create_access_token
from app.users.models import User

pytestmark = pytest.mark.anyio

PASSWORD = "correct horse battery"
ACCOUNT = {"email": "asha@example.com", "password": PASSWORD, "full_name": "Asha Rao"}


async def register(client: AsyncClient) -> dict:
    response = await client.post("/auth/register", json=ACCOUNT)
    assert response.status_code == 201, response.text
    return response.json()


async def login(client: AsyncClient, password: str = PASSWORD) -> Response:
    return await client.post("/auth/login", json={"email": ACCOUNT["email"], "password": password})


async def refresh(client: AsyncClient, token: str) -> Response:
    return await client.post("/auth/refresh", json={"refresh_token": token})


async def get_me(client: AsyncClient, token: str) -> Response:
    return await client.get("/users/me", headers={"Authorization": f"Bearer {token}"})


# Registration


async def test_register_stores_a_hash_and_returns_no_secrets(
    client: AsyncClient, session: AsyncSession
) -> None:
    response = await client.post("/auth/register", json=ACCOUNT | {"email": "Asha@Example.com"})

    assert response.status_code == 201
    body = response.json()
    assert body["email"] == "asha@example.com"
    assert body["is_admin"] is False
    assert not any("password" in key for key in body)
    user = await session.scalar(select(User))
    assert user.password_hash.startswith("$argon2id$")


async def test_register_ignores_is_admin(client: AsyncClient) -> None:
    response = await client.post("/auth/register", json=ACCOUNT | {"is_admin": True})

    assert response.json()["is_admin"] is False


async def test_duplicate_email_is_rejected_in_any_case(client: AsyncClient) -> None:
    await register(client)

    response = await client.post("/auth/register", json=ACCOUNT | {"email": "ASHA@example.com"})

    assert response.status_code == 409


@pytest.mark.parametrize(
    "change",
    [
        {"email": "not-an-email"},
        {"password": "too-short"},
        {"password": "x" * 129},
        {"full_name": "   "},
        {"full_name": "nul\x00byte"},
    ],
)
async def test_invalid_registration_is_rejected(client: AsyncClient, change: dict) -> None:
    response = await client.post("/auth/register", json=ACCOUNT | change)

    assert response.status_code == 422


# Login and access tokens


async def test_login_gives_access_to_own_profile(client: AsyncClient) -> None:
    user = await register(client)

    tokens = (await login(client)).json()
    response = await get_me(client, tokens["access_token"])

    assert response.status_code == 200
    assert response.json() == user


async def test_login_failures_look_the_same(client: AsyncClient, session: AsyncSession) -> None:
    unknown_email = await login(client)
    await register(client)
    wrong_password = await login(client, "wrong password")
    await session.execute(update(User).values(is_active=False))
    await session.commit()
    inactive = await login(client)

    assert {r.status_code for r in (unknown_email, wrong_password, inactive)} == {401}
    assert unknown_email.json() == wrong_password.json() == inactive.json()


async def test_missing_token_is_rejected(client: AsyncClient) -> None:
    response = await client.get("/users/me")

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


async def test_untrustworthy_access_tokens_are_rejected(
    client: AsyncClient, settings: Settings
) -> None:
    user_id = (await register(client))["id"]
    key = settings.jwt_secret_key.get_secret_value()
    now = datetime.now(UTC)
    claims = {"sub": str(user_id), "exp": now + timedelta(minutes=5)}
    # The same claims are accepted when signed properly, so each case fails for its own reason.
    assert (await get_me(client, jwt.encode(claims, key, "HS256"))).status_code == 200

    bad_tokens = {
        "malformed": "abc",
        "wrong key": jwt.encode(claims, "another-secret-" * 3, "HS256"),
        "unsigned": jwt.encode(claims, None, "none"),
        "expired": jwt.encode(claims | {"exp": now - timedelta(seconds=1)}, key, "HS256"),
        "no expiry": jwt.encode({"sub": str(user_id)}, key, "HS256"),
        "bad subject": jwt.encode(claims | {"sub": "admin"}, key, "HS256"),
        "unknown user": create_access_token(user_id + 1000, settings),
    }
    for name, token in bad_tokens.items():
        assert (await get_me(client, token)).status_code == 401, name


async def test_deactivated_user_is_locked_out_immediately(
    client: AsyncClient, session: AsyncSession
) -> None:
    await register(client)
    tokens = (await login(client)).json()
    await session.execute(update(User).values(is_active=False))
    await session.commit()

    assert (await get_me(client, tokens["access_token"])).status_code == 401
    assert (await refresh(client, tokens["refresh_token"])).status_code == 401


# Refresh and logout


async def test_only_the_refresh_token_hash_is_stored(
    client: AsyncClient, session: AsyncSession
) -> None:
    await register(client)
    raw_token = (await login(client)).json()["refresh_token"]

    stored = await session.scalar(select(RefreshToken))

    assert stored.token_hash != raw_token
    assert len(stored.token_hash) == 64


async def test_refresh_returns_a_working_new_pair(client: AsyncClient) -> None:
    await register(client)
    first = (await login(client)).json()

    response = await refresh(client, first["refresh_token"])

    assert response.status_code == 200
    second = response.json()
    assert second["refresh_token"] != first["refresh_token"]
    assert (await get_me(client, second["access_token"])).status_code == 200
    assert (await refresh(client, second["refresh_token"])).status_code == 200


async def test_reused_token_revokes_its_family_only(client: AsyncClient) -> None:
    await register(client)
    stolen = (await login(client)).json()["refresh_token"]
    other_login = (await login(client)).json()["refresh_token"]
    current = (await refresh(client, stolen)).json()["refresh_token"]

    assert (await refresh(client, stolen)).status_code == 401

    assert (await refresh(client, current)).status_code == 401
    assert (await refresh(client, other_login)).status_code == 200


async def test_expired_and_unknown_refresh_tokens_are_rejected(
    client: AsyncClient, session: AsyncSession
) -> None:
    await register(client)
    token = (await login(client)).json()["refresh_token"]
    await session.execute(update(RefreshToken).values(expires_at=datetime.now(UTC)))
    await session.commit()

    assert (await refresh(client, token)).status_code == 401
    assert (await refresh(client, "unknown")).status_code == 401


async def test_logout_ends_the_session(client: AsyncClient) -> None:
    await register(client)
    token = (await login(client)).json()["refresh_token"]

    for value in (token, token, "unknown"):
        response = await client.post("/auth/logout", json={"refresh_token": value})
        assert response.status_code == 204

    assert (await refresh(client, token)).status_code == 401
