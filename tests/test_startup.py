from fastapi.testclient import TestClient
from pydantic import RedisDsn

from app.core.config import Settings
from app.main import create_app


def test_startup_connects_the_configured_cache(settings: Settings, redis_url: str) -> None:
    """Other tests replace the cache, so only this one checks that REDIS_URL is used."""
    app = create_app(settings.model_copy(update={"redis_url": RedisDsn(redis_url)}))

    with TestClient(app) as client:
        lookup = client.portal.call(app.state.cache.get, 1)

    # Without Redis, or when it cannot be reached, there is no version.
    assert lookup.version is not None
