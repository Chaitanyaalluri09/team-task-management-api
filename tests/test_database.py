from typing import Annotated

from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.database import get_session
from app.main import create_app
from app.users.models import User


def test_request_session_discards_uncommitted_work(settings: Settings) -> None:
    app = create_app(settings)

    @app.post("/uncommitted-user")
    async def add_user(session: Annotated[AsyncSession, Depends(get_session)]) -> int:
        session.add(User(email="a@example.com", password_hash="x", full_name="A"))
        await session.flush()
        return await session.scalar(select(func.count()).select_from(User))

    with TestClient(app) as client:
        # Each request sees only its own row, because the previous one was rolled back.
        assert client.post("/uncommitted-user").json() == 1
        assert client.post("/uncommitted-user").json() == 1
