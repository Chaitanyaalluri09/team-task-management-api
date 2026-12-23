"""Measure GET /projects/{id} over HTTP with the cache off, on, and with Redis stopped.

Usage: python -m scripts.seed, then python -m scripts.benchmark

It starts its own API server on taskapp_perf. It also stops this project's Redis container for the
last scenario and starts it again afterwards.
"""

import asyncio
import multiprocessing
import subprocess
import time
from statistics import median, quantiles

import httpx2
import uvicorn

from app.core.config import Settings, get_settings
from app.core.security import create_access_token
from app.main import create_app
from scripts.seed import perf_database_url

PORT = 8124
SECONDS = 3
CLIENTS = (1, 10)
# User 1 belongs to team 1, which owns both projects.
USER = 1
PROJECTS = {"large (19,824 tasks)": 1, "typical (about 140 tasks)": 51}
# Not the database that the application normally uses.
REDIS_URL = "redis://127.0.0.1:6379/14"


def run_server(redis_url: str | None) -> None:
    settings = Settings(database_url=perf_database_url(), redis_url=redis_url)
    uvicorn.run(create_app(settings), port=PORT, log_level="error")


async def measure(project_id: int, clients: int) -> list[float]:
    """Send requests for a few seconds and return each response time in milliseconds."""
    token = create_access_token(USER, get_settings())
    times: list[float] = []

    async def one_client(client: httpx2.AsyncClient, until: float) -> None:
        while (started := time.perf_counter()) < until:
            response = await client.get(f"/api/v1/projects/{project_id}")
            times.append((time.perf_counter() - started) * 1000)
            response.raise_for_status()

    async with httpx2.AsyncClient(
        base_url=f"http://127.0.0.1:{PORT}", headers={"Authorization": f"Bearer {token}"}
    ) as client:
        # Opens the connections and fills the caches. These requests are not counted.
        await asyncio.gather(
            *(one_client(client, time.perf_counter() + 0.5) for _ in range(clients))
        )
        times.clear()
        await asyncio.gather(
            *(one_client(client, time.perf_counter() + SECONDS) for _ in range(clients))
        )
    return times


def wait_until_ready() -> None:
    for _ in range(100):
        try:
            httpx2.get(f"http://127.0.0.1:{PORT}/health")
            return
        except httpx2.TransportError:
            time.sleep(0.1)
    raise RuntimeError("The API did not start")


def run_scenario(name: str, redis_url: str | None) -> None:
    server = multiprocessing.Process(target=run_server, args=(redis_url,), daemon=True)
    server.start()
    try:
        wait_until_ready()
        for project, project_id in PROJECTS.items():
            for clients in CLIENTS:
                times = asyncio.run(measure(project_id, clients))
                p95 = quantiles(times, n=20)[-1]
                print(
                    f"| {project} | {clients} | {name} | {median(times):.1f} | {p95:.1f} "
                    f"| {len(times) / SECONDS:.0f} |",
                    flush=True,
                )
    finally:
        server.terminate()
        server.join()


def main() -> None:
    print("| Project | Clients | Cache | p50 ms | p95 ms | Requests/s |\n|---|---|---|---|---|---|")
    run_scenario("off", None)
    run_scenario("on", REDIS_URL)
    try:
        subprocess.run(["docker", "compose", "stop", "redis"], check=True, capture_output=True)
        run_scenario("Redis stopped", REDIS_URL)
    finally:
        subprocess.run(
            ["docker", "compose", "up", "-d", "--wait", "redis"], check=True, capture_output=True
        )


if __name__ == "__main__":
    main()
