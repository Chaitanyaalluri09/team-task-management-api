"""Create the first admin, or promote an existing user.

Usage: python -m app.users.create_admin someone@example.com
"""

import argparse
import asyncio
import sys
from getpass import getpass

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.schemas import RegisterRequest
from app.auth.service import register
from app.core.config import get_settings
from app.core.database import create_engine, create_session_factory
from app.core.fields import Email
from app.users.models import User


async def promote(session: AsyncSession, email: str) -> bool:
    """Make an existing user an active admin. Return False if there is no such user."""
    user = await session.scalar(select(User).where(User.email == email))
    if user is None:
        return False
    user.is_admin = True
    user.is_active = True
    await session.commit()
    return True


async def save_admin(email: str, new_user: RegisterRequest | None = None) -> bool:
    engine = create_engine(str(get_settings().database_url))
    try:
        async with create_session_factory(engine)() as session:
            if new_user is not None:
                await register(session, new_user)
            return await promote(session, email)
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Create or promote an admin.")
    parser.add_argument("email")
    try:
        email = TypeAdapter(Email).validate_python(parser.parse_args().email)
        if asyncio.run(save_admin(email)):
            print(f"{email} is now an admin.")
            return

        print("No user has this email, so a new one will be created.")
        full_name = input("Full name: ")
        # getpass hides the typing. An argument would be saved in the shell history.
        password = getpass("Password (12 to 128 characters): ")
        if password != getpass("Repeat password: "):
            sys.exit("The passwords do not match.")
        new_user = RegisterRequest(email=email, password=password, full_name=full_name)
    except ValidationError as error:
        # Print the messages only: the full error could include the password.
        sys.exit("\n".join(f"{'.'.join(map(str, e['loc']))} {e['msg']}" for e in error.errors()))
    asyncio.run(save_admin(email, new_user))
    print(f"Admin {email} was created.")


if __name__ == "__main__":
    main()
