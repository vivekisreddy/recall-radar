"""Shared FastAPI dependencies. Routes declare what they need:

def list_items(user: CurrentUser, db: DbSession): ...      # login required
def search(user: OptionalUser, db: DbSession): ...         # works either way
"""

from typing import Annotated

from fastapi import Depends
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from recall_radar.api.errors import ApiError
from recall_radar.core.security import decode_access_token
from recall_radar.db import get_db
from recall_radar.models import User

DbSession = Annotated[Session, Depends(get_db)]

# tokenUrl powers the "Authorize" button on /docs. auto_error=False: we raise our own error shape.
_bearer = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/token", auto_error=False)


def _not_authenticated(message: str) -> ApiError:
    return ApiError(401, "not_authenticated", message, headers={"WWW-Authenticate": "Bearer"})


def get_optional_user(db: DbSession, token: Annotated[str | None, Depends(_bearer)]) -> User | None:
    if not token:
        return None
    user_id = decode_access_token(token)
    user = db.get(User, user_id) if user_id else None
    if user is None:  # bad signature, expired, or the account was deleted
        raise _not_authenticated("Invalid or expired token")
    return user


def get_current_user(user: Annotated[User | None, Depends(get_optional_user)]) -> User:
    if user is None:
        raise _not_authenticated("Sign in to continue")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
OptionalUser = Annotated[User | None, Depends(get_optional_user)]
