"""Password hashing and login tokens.

- Passwords: Argon2id via pwdlib (the hashing FastAPI's docs recommend). Only the hash is stored.
- Tokens: HS256 JWTs signed with JWT_SECRET. `sub` = user id, `exp` = expiry.

Stub scope (TODO before launch): refresh tokens / revocation, email verification, password reset,
rate limiting on login. Kept behind these two functions so swapping to Clerk/Supabase later only
touches this module and api/deps.py.
"""

import uuid
from datetime import UTC, datetime, timedelta

import jwt
from pwdlib import PasswordHash

from recall_radar.config import get_settings

_hasher = PasswordHash.recommended()
_ALGORITHM = "HS256"

# Hashed once so login takes the same time whether or not the email exists (no account probing).
_DUMMY_HASH = _hasher.hash("not-a-real-password")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    if password_hash is None:
        _hasher.verify(password, _DUMMY_HASH)
        return False
    return _hasher.verify(password, password_hash)


def create_access_token(user_id: uuid.UUID, *, minutes: int | None = None) -> tuple[str, int]:
    """Returns (token, lifetime in seconds)."""
    settings = get_settings()
    lifetime = timedelta(minutes=minutes if minutes is not None else settings.access_token_minutes)
    now = datetime.now(UTC)
    token = jwt.encode(
        {"sub": str(user_id), "iat": now, "exp": now + lifetime},
        settings.jwt_secret,
        algorithm=_ALGORITHM,
    )
    return token, int(lifetime.total_seconds())


def decode_access_token(token: str) -> uuid.UUID | None:
    """The user id in a valid, unexpired token, or None for anything else."""
    try:
        payload = jwt.decode(
            token,
            get_settings().jwt_secret,
            algorithms=[_ALGORITHM],
            options={"require": ["exp", "sub"]},
        )
        return uuid.UUID(payload["sub"])
    except (jwt.PyJWTError, ValueError):
        return None
