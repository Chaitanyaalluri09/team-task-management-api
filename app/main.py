from fastapi import FastAPI

from app.core.config import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create the application. Tests can pass their own settings."""
    settings = settings or get_settings()
    app = FastAPI(title=settings.app_name)

    @app.get("/health", tags=["health"])
    async def health() -> dict[str, str]:
        """Report that the process is running. It deliberately does not check the database."""
        return {"status": "ok"}

    return app
