from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.auth.router import router as auth_router
from app.core.cache import TaskCountCache
from app.core.config import Settings, get_settings
from app.core.database import create_engine, create_session_factory
from app.projects.router import router as projects_router
from app.tasks.router import router as tasks_router
from app.teams.router import router as teams_router
from app.users.router import router as users_router

API_PREFIX = "/api/v1"


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create the application. Tests can pass their own settings."""
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Create the engine and cache at startup and close their connections at shutdown."""
        engine = create_engine(str(settings.database_url))
        app.state.session_factory = create_session_factory(engine)
        cache = TaskCountCache(str(settings.redis_url) if settings.redis_url else None)
        app.state.cache = cache
        try:
            yield
        finally:
            await cache.close()
            await engine.dispose()

    app = FastAPI(title=settings.app_name, lifespan=lifespan)
    app.state.settings = settings
    app.include_router(auth_router, prefix=API_PREFIX)
    app.include_router(users_router, prefix=API_PREFIX)
    app.include_router(teams_router, prefix=API_PREFIX)
    app.include_router(projects_router, prefix=API_PREFIX)
    app.include_router(tasks_router, prefix=API_PREFIX)

    @app.get("/health", tags=["health"])
    async def health() -> dict[str, str]:
        """Report that the process is running. It deliberately does not check the database."""
        return {"status": "ok"}

    return app
