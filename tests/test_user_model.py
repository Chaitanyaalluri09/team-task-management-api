import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.users.models import User

pytestmark = pytest.mark.anyio


def make_user(email: str = "asha@example.com") -> User:
    return User(email=email, password_hash="not-a-real-hash", full_name="Asha Rao")


async def test_database_fills_in_defaults(session: AsyncSession) -> None:
    user = make_user()
    session.add(user)
    await session.commit()

    assert user.id is not None
    assert user.is_admin is False
    assert user.is_active is True
    assert user.created_at.tzinfo is not None
    assert user.updated_at == user.created_at


async def test_updated_at_is_readable_after_an_update(session: AsyncSession) -> None:
    user = make_user()
    session.add(user)
    await session.commit()

    user.full_name = "Asha R"
    await session.commit()

    # Without eager_defaults this access raises MissingGreenlet.
    assert user.updated_at >= user.created_at


async def test_duplicate_email_is_rejected(session: AsyncSession) -> None:
    session.add(make_user())
    await session.commit()

    session.add(make_user())
    with pytest.raises(IntegrityError, match="uq_users_email"):
        await session.commit()


async def test_uppercase_email_is_rejected(session: AsyncSession) -> None:
    session.add(make_user("Asha@example.com"))
    with pytest.raises(IntegrityError, match="ck_users_email_lowercase"):
        await session.commit()


@pytest.mark.parametrize("attempt", [1, 2])
async def test_committed_rows_do_not_leak_between_tests(
    session: AsyncSession, attempt: int
) -> None:
    """The second run fails if the first run's commit was not undone."""
    assert await session.scalar(select(func.count()).select_from(User)) == 0
    session.add(make_user())
    await session.commit()
