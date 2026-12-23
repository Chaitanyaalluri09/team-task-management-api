import asyncio

import pytest
from httpx2 import AsyncClient
from sqlalchemy import delete, select

from app.core.config import Settings
from app.core.database import create_engine, create_session_factory
from app.users import create_admin
from app.users.models import User
from tests.conftest import MakeUser

PASSWORD = "correct horse battery"


@pytest.mark.anyio
async def test_only_admins_can_manage_users(client: AsyncClient, make_user: MakeUser) -> None:
    user = await make_user("asha")

    listed = await client.get("/users", headers=user.headers)
    updated = await client.patch(f"/users/{user.id}", json={"is_admin": True}, headers=user.headers)

    assert (listed.status_code, updated.status_code) == (403, 403)
    assert (await client.get("/users")).status_code == 401


@pytest.mark.anyio
async def test_admin_lists_users_in_pages(client: AsyncClient, make_user: MakeUser) -> None:
    admin = await make_user("admin", is_admin=True)
    for name in ("asha", "ravi"):
        await make_user(name)

    async def names(query: str) -> list[str]:
        response = await client.get(f"/users{query}", headers=admin.headers)
        return [user["full_name"] for user in response.json()]

    assert await names("") == ["admin", "asha", "ravi"]
    assert await names("?limit=1&offset=1") == ["asha"]
    assert (await client.get("/users?limit=101", headers=admin.headers)).status_code == 422


@pytest.mark.anyio
async def test_admin_can_grant_and_revoke_admin(client: AsyncClient, make_user: MakeUser) -> None:
    admin, user = await make_user("admin", is_admin=True), await make_user("asha")
    url = f"/users/{user.id}"

    granted = await client.patch(url, json={"is_admin": True}, headers=admin.headers)
    assert (granted.json()["is_admin"], granted.json()["is_active"]) == (True, True)
    assert (await client.get("/users", headers=user.headers)).status_code == 200

    await client.patch(url, json={"is_admin": False}, headers=admin.headers)
    assert (await client.get("/users", headers=user.headers)).status_code == 403


@pytest.mark.anyio
async def test_admin_cannot_change_own_status(client: AsyncClient, make_user: MakeUser) -> None:
    admin = await make_user("admin", is_admin=True)

    for change in ({"is_admin": False}, {"is_active": False}):
        response = await client.patch(f"/users/{admin.id}", json=change, headers=admin.headers)
        assert response.status_code == 409
    missing = await client.patch("/users/999999", json={}, headers=admin.headers)
    assert missing.status_code == 404


@pytest.mark.anyio
async def test_reactivation_does_not_restore_old_sessions(
    client: AsyncClient, make_user: MakeUser
) -> None:
    admin = await make_user("admin", is_admin=True)
    account = {"email": "asha@example.com", "password": PASSWORD}
    user = await client.post("/auth/register", json=account | {"full_name": "Asha"})
    tokens = (await client.post("/auth/login", json=account)).json()
    url, bearer = (
        f"/users/{user.json()['id']}",
        {"Authorization": f"Bearer {tokens['access_token']}"},
    )

    await client.patch(url, json={"is_active": False}, headers=admin.headers)
    assert (await client.get("/users/me", headers=bearer)).status_code == 401

    await client.patch(url, json={"is_active": True}, headers=admin.headers)
    old_session = {"refresh_token": tokens["refresh_token"]}
    assert (await client.post("/auth/refresh", json=old_session)).status_code == 401
    assert (await client.post("/auth/login", json=account)).status_code == 200


# The script opens its own connection and commits, so the test removes the user afterwards.


def take_users(settings: Settings) -> list[User]:
    """Return all users and delete them."""

    async def take() -> list[User]:
        engine = create_engine(str(settings.database_url))
        async with create_session_factory(engine)() as session:
            users = list(await session.scalars(select(User)))
            await session.execute(delete(User))
            await session.commit()
        await engine.dispose()
        return users

    return asyncio.run(take())


def test_script_creates_then_promotes_an_admin(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(create_admin, "get_settings", lambda: settings)
    monkeypatch.setattr("builtins.input", lambda _: "Asha Rao")
    monkeypatch.setattr(create_admin, "getpass", lambda _: PASSWORD)
    monkeypatch.setattr("sys.argv", ["create_admin", "Asha@Example.com"])
    try:
        create_admin.main()
        create_admin.main()
    finally:
        users = take_users(settings)

    assert [(user.email, user.is_admin) for user in users] == [("asha@example.com", True)]
    output = capsys.readouterr().out
    assert "was created" in output
    assert "is now an admin" in output


def test_script_does_not_print_a_rejected_password(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(create_admin, "get_settings", lambda: settings)
    monkeypatch.setattr("builtins.input", lambda _: "Asha Rao")
    monkeypatch.setattr(create_admin, "getpass", lambda _: "s3cret")
    monkeypatch.setattr("sys.argv", ["create_admin", "asha@example.com"])

    with pytest.raises(SystemExit) as error:
        create_admin.main()

    assert "password" in str(error.value)
    assert "s3cret" not in str(error.value)


def test_script_rejects_passwords_that_differ(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    passwords = iter([PASSWORD, PASSWORD + "!"])
    monkeypatch.setattr(create_admin, "get_settings", lambda: settings)
    monkeypatch.setattr("builtins.input", lambda _: "Asha Rao")
    monkeypatch.setattr(create_admin, "getpass", lambda _: next(passwords))
    monkeypatch.setattr("sys.argv", ["create_admin", "asha@example.com"])
    try:
        with pytest.raises(SystemExit, match="do not match"):
            create_admin.main()
    finally:
        users = take_users(settings)

    assert users == []
