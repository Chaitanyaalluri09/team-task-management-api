import hashlib
import secrets
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi.concurrency import run_in_threadpool

from app.core.config import Settings

JWT_ALGORITHM = "HS256"

password_hasher = PasswordHasher()
# Checked when an email is unknown, so that login takes about as long as for a real user.
DUMMY_PASSWORD_HASH = password_hasher.hash(secrets.token_urlsafe(32))


async def hash_password(password: str) -> str:
    """Hash with Argon2 in a worker thread, because it would block the event loop."""
    return await run_in_threadpool(password_hasher.hash, password)


async def verify_password(password: str, password_hash: str | None) -> bool:
    """Check a password. Pass None for an unknown user: the work is done, the result is False."""
    try:
        await run_in_threadpool(
            password_hasher.verify, password_hash or DUMMY_PASSWORD_HASH, password
        )
    except VerifyMismatchError:
        return False
    return password_hash is not None


def create_access_token(user_id: int, settings: Settings) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret_key.get_secret_value(), JWT_ALGORITHM)


def read_access_token(token: str, settings: Settings) -> int | None:
    """Return the user ID, or None if the token is forged, expired or malformed."""
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key.get_secret_value(),
            # Fixed here, so a token cannot choose its own algorithm.
            algorithms=[JWT_ALGORITHM],
            options={"require": ["sub", "exp"]},
        )
        return int(payload["sub"])
    except (jwt.InvalidTokenError, ValueError):
        return None


def create_refresh_token() -> str:
    return secrets.token_urlsafe(32)


def hash_refresh_token(token: str) -> str:
    """A fast hash is enough here: the token is random and too long to guess."""
    return hashlib.sha256(token.encode()).hexdigest()
