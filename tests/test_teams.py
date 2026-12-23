from dataclasses import dataclass

import pytest
from httpx2 import AsyncClient, Response
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.teams.models import TeamMembership
from app.users.models import User
from tests.conftest import Account, MakeUser

pytestmark = pytest.mark.anyio


@dataclass
class Scene:
    """One team, and one person for each way of relating to it."""

    team_id: int
    people: dict[str, Account]

    @property
    def url(self) -> str:
        return f"/teams/{self.team_id}"

    def headers(self, name: str) -> dict[str, str]:
        return self.people[name].headers

    def member_url(self, name: str) -> str:
        return f"{self.url}/members/{self.people[name].id}"


async def create_team(client: AsyncClient, user: Account, name: str = "Support") -> int:
    response = await client.post("/teams", json={"name": name}, headers=user.headers)
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def add_member(
    client: AsyncClient, team_id: int, by: Account, email: str, role: str = "member"
) -> Response:
    return await client.post(
        f"/teams/{team_id}/members", json={"email": email, "role": role}, headers=by.headers
    )


@pytest.fixture
async def scene(client: AsyncClient, make_user: MakeUser) -> Scene:
    people = {name: await make_user(name) for name in ("manager", "member", "outsider", "newcomer")}
    people["admin"] = await make_user("admin", is_admin=True)
    team_id = await create_team(client, people["manager"])
    response = await add_member(client, team_id, people["manager"], people["member"].email)
    assert response.status_code == 201, response.text
    # The outsider manages another team, which must give no rights here.
    await create_team(client, people["outsider"], "Other")
    return Scene(team_id, people)


# Teams


async def test_creator_becomes_manager(client: AsyncClient, make_user: MakeUser) -> None:
    user = await make_user("asha")
    team_id = await create_team(client, user, "  Support  ")

    body = (await client.get(f"/teams/{team_id}", headers=user.headers)).json()

    assert body["name"] == "Support"
    assert [(m["user_id"], m["role"]) for m in body["members"]] == [(user.id, "manager")]
    assert "password_hash" not in body["members"][0]


async def test_team_list_shows_own_teams_and_all_for_admin(
    client: AsyncClient, scene: Scene
) -> None:
    async def names(person: str, query: str = "") -> list[str]:
        response = await client.get(f"/teams{query}", headers=scene.headers(person))
        return [team["name"] for team in response.json()]

    assert await names("member") == ["Support"]
    assert await names("outsider") == ["Other"]
    assert await names("newcomer") == []
    assert await names("admin") == ["Support", "Other"]
    assert await names("admin", "?limit=1&offset=1") == ["Other"]


async def test_login_is_required(client: AsyncClient) -> None:
    assert (await client.get("/teams")).status_code == 401


@pytest.mark.parametrize("team_id", ["0", "2147483648", "abc"])
async def test_invalid_team_id_is_rejected(
    client: AsyncClient, make_user: MakeUser, team_id: str
) -> None:
    user = await make_user("asha")

    assert (await client.get(f"/teams/{team_id}", headers=user.headers)).status_code == 422


# Permissions: every action, tried by every kind of person


@pytest.mark.parametrize(
    ("person", "view", "manage"),
    [("admin", 200, None), ("manager", 200, None), ("member", 200, 403), ("outsider", 404, 404)],
)
async def test_permissions(
    client: AsyncClient, scene: Scene, person: str, view: int, manage: int | None
) -> None:
    """manage=None means that managing is allowed."""
    headers = scene.headers(person)
    member = scene.member_url("member")
    newcomer = {"email": scene.people["newcomer"].email}

    responses = [
        await client.get(scene.url, headers=headers),
        await client.post(f"{scene.url}/members", json=newcomer, headers=headers),
        await client.patch(member, json={"role": "manager"}, headers=headers),
        await client.delete(member, headers=headers),
    ]

    expected = [view, manage or 201, manage or 200, manage or 204]
    assert [response.status_code for response in responses] == expected


async def test_hidden_and_missing_teams_look_the_same(client: AsyncClient, scene: Scene) -> None:
    headers = scene.headers("outsider")

    hidden = await client.get(scene.url, headers=headers)
    missing = await client.get("/teams/999999", headers=headers)

    assert hidden.status_code == missing.status_code == 404
    assert hidden.json() == missing.json()


async def test_role_changes_apply_to_the_next_request(client: AsyncClient, scene: Scene) -> None:
    """The member's access token stays the same throughout."""
    newcomer = scene.people["newcomer"].email
    member = scene.people["member"]
    assert (await add_member(client, scene.team_id, member, newcomer)).status_code == 403

    await client.patch(
        scene.member_url("member"), json={"role": "manager"}, headers=scene.headers("manager")
    )
    assert (await add_member(client, scene.team_id, member, newcomer)).status_code == 201

    await client.delete(scene.member_url("member"), headers=scene.headers("manager"))
    assert (await client.get(scene.url, headers=member.headers)).status_code == 404


# Members


async def test_adding_the_wrong_person_is_rejected(
    client: AsyncClient, scene: Scene, session: AsyncSession
) -> None:
    manager, newcomer = scene.people["manager"], scene.people["newcomer"]
    await session.execute(update(User).where(User.id == newcomer.id).values(is_active=False))
    await session.commit()

    async def add(email: str, role: str = "member") -> int:
        return (await add_member(client, scene.team_id, manager, email, role)).status_code

    assert await add(scene.people["member"].email) == 409
    assert await add("nobody@example.com") == 404
    assert await add(newcomer.email) == 404
    assert await add(scene.people["outsider"].email, "owner") == 422


async def test_last_manager_cannot_be_demoted_or_removed(client: AsyncClient, scene: Scene) -> None:
    url = scene.member_url("manager")
    for person in ("manager", "admin"):
        headers = scene.headers(person)
        demoted = await client.patch(url, json={"role": "member"}, headers=headers)
        removed = await client.delete(url, headers=headers)
        assert (demoted.status_code, removed.status_code) == (409, 409)

    headers = scene.headers("manager")
    await client.patch(scene.member_url("member"), json={"role": "manager"}, headers=headers)
    assert (await client.delete(url, headers=headers)).status_code == 204


async def test_changing_someone_outside_the_team_gives_404(
    client: AsyncClient, scene: Scene
) -> None:
    url, headers = scene.member_url("newcomer"), scene.headers("manager")

    assert (await client.patch(url, json={"role": "member"}, headers=headers)).status_code == 404
    assert (await client.delete(url, headers=headers)).status_code == 404


async def test_database_rejects_unknown_roles(scene: Scene, session: AsyncSession) -> None:
    session.add(
        TeamMembership(team_id=scene.team_id, user_id=scene.people["newcomer"].id, role="owner")
    )
    with pytest.raises(IntegrityError, match="ck_team_memberships_role"):
        await session.commit()
