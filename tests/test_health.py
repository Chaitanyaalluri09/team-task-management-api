from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def test_health_returns_ok() -> None:
    settings = Settings(
        _env_file=None,
        app_name="Test API",
        database_url="postgresql+asyncpg://user:password@localhost/test",
        jwt_secret_key="x" * 32,
    )
    app = create_app(settings)

    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert app.title == "Test API"
