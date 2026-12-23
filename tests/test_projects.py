import pytest
from httpx2 import AsyncClient

from tests.conftest import Scene

pytestmark = pytest.mark.anyio


async def create_project(client: AsyncClient, scene: Scene, name: str = "Website") -> dict:
    response = await client.post(
        f"{scene.url}/projects", json={"name": name}, headers=scene.headers("manager")
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.parametrize(
    ("person", "view", "manage"),
    [("admin", 200, None), ("manager", 200, None), ("member", 200, 403), ("outsider", 404, 404)],
)
async def test_permissions(
    client: AsyncClient, scene: Scene, person: str, view: int, manage: int | None
) -> None:
    """manage=None means that managing is allowed."""
    url = f"/projects/{(await create_project(client, scene))['id']}"
    headers = scene.headers(person)

    responses = [
        await client.get(url, headers=headers),
        await client.get(f"{scene.url}/projects", headers=headers),
        await client.post(f"{scene.url}/projects", json={"name": "New"}, headers=headers),
        await client.patch(url, json={"name": "Renamed"}, headers=headers),
    ]

    expected = [view, view, manage or 201, manage or 200]
    assert [response.status_code for response in responses] == expected


async def test_hidden_and_missing_projects_look_the_same(client: AsyncClient, scene: Scene) -> None:
    project = await create_project(client, scene)
    headers = scene.headers("outsider")

    hidden = await client.get(f"/projects/{project['id']}", headers=headers)
    missing = await client.get("/projects/999999", headers=headers)

    assert hidden.status_code == missing.status_code == 404
    assert hidden.json() == missing.json()


async def test_project_names_are_unique_within_a_team(client: AsyncClient, scene: Scene) -> None:
    await create_project(client, scene)
    other = await create_project(client, scene, "Other")
    headers, body = scene.headers("manager"), {"name": "Website"}

    created = await client.post(f"{scene.url}/projects", json=body, headers=headers)
    renamed = await client.patch(f"/projects/{other['id']}", json=body, headers=headers)
    # The admin sees both teams. The second team may use the same name.
    teams = (await client.get("/teams", headers=scene.headers("admin"))).json()
    elsewhere = await client.post(
        f"/teams/{teams[1]['id']}/projects", json=body, headers=scene.headers("outsider")
    )

    assert (created.status_code, renamed.status_code) == (409, 409)
    assert elsewhere.status_code == 201


async def test_update_changes_only_the_fields_sent(client: AsyncClient, scene: Scene) -> None:
    url = f"/projects/{(await create_project(client, scene))['id']}"
    headers = scene.headers("manager")

    described = await client.patch(url, json={"description": "New site"}, headers=headers)
    assert (described.json()["name"], described.json()["description"]) == ("Website", "New site")

    cleared = await client.patch(url, json={"description": None}, headers=headers)
    assert cleared.json()["description"] is None
    for field in ("name", "archived"):
        assert (await client.patch(url, json={field: None}, headers=headers)).status_code == 422


async def test_archived_project_is_hidden_and_read_only(client: AsyncClient, scene: Scene) -> None:
    project = await create_project(client, scene)
    url, headers = f"/projects/{project['id']}", scene.headers("manager")
    task_body = {"title": "Task"}
    task = (await client.post(f"{url}/tasks", json=task_body, headers=headers)).json()
    task_url = f"/tasks/{task['id']}"

    async def listed(query: str = "") -> int:
        return len((await client.get(f"{scene.url}/projects{query}", headers=headers)).json())

    archived = await client.patch(url, json={"archived": True}, headers=headers)
    assert archived.json()["archived_at"] is not None
    assert (await listed(), await listed("?include_archived=true")) == (0, 1)

    refused = [
        await client.patch(url, json={"name": "Renamed"}, headers=headers),
        await client.post(f"{url}/tasks", json=task_body, headers=headers),
        await client.patch(task_url, json={"status": "done"}, headers=headers),
        await client.delete(task_url, headers=headers),
    ]
    assert [response.status_code for response in refused] == [409] * 4
    assert (await client.get(task_url, headers=headers)).status_code == 200

    restored = await client.patch(url, json={"archived": False, "name": "Renamed"}, headers=headers)
    assert (restored.json()["archived_at"], restored.json()["name"]) == (None, "Renamed")
    assert (await client.delete(task_url, headers=headers)).status_code == 204


async def test_task_counts_cover_this_project_only(client: AsyncClient, scene: Scene) -> None:
    project, other = await create_project(client, scene), await create_project(client, scene, "B")
    headers = scene.headers("manager")
    for project_id, status in [
        (project["id"], "todo"),
        (project["id"], "done"),
        (project["id"], "done"),
        (other["id"], "in_progress"),
    ]:
        task = await client.post(
            f"/projects/{project_id}/tasks", json={"title": "T"}, headers=headers
        )
        await client.patch(f"/tasks/{task.json()['id']}", json={"status": status}, headers=headers)

    body = (await client.get(f"/projects/{project['id']}", headers=headers)).json()

    assert body["task_counts"] == {"todo": 1, "in_progress": 0, "done": 2}
