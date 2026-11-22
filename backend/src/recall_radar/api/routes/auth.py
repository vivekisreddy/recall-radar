"""Sign up, sign in, and "who am I". See core/security.py for what this stub does and doesn't do."""

from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from recall_radar.api.deps import CurrentUser, DbSession
from recall_radar.api.errors import ApiError
from recall_radar.api.schemas import SignupIn, Token, UserOut
from recall_radar.core.security import create_access_token, hash_password, verify_password
from recall_radar.models import User

router = APIRouter(prefix="/auth", tags=["auth"])


def _normalize_email(email: str) -> str:
    return email.strip().lower()


@router.post("/signup", response_model=Token, status_code=status.HTTP_201_CREATED)
def signup(body: SignupIn, db: DbSession) -> Token:
    """Create an account and return a token, so the user is signed in straight away."""
    user = User(
        email=_normalize_email(body.email),
        password_hash=hash_password(body.password),
        display_name=body.display_name,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:  # unique constraint on users.email
        db.rollback()
        raise ApiError(409, "email_taken", "An account with this email already exists") from None
    token, expires_in = create_access_token(user.id)
    return Token(access_token=token, expires_in=expires_in)


@router.post("/token", response_model=Token)
def login(form: Annotated[OAuth2PasswordRequestForm, Depends()], db: DbSession) -> Token:
    """Sign in. Standard OAuth2 password form: `username` (your email) + `password`,
    sent as application/x-www-form-urlencoded."""
    user = db.scalars(
        select(User).where(func.lower(User.email) == _normalize_email(form.username))
    ).one_or_none()
    if not verify_password(form.password, user.password_hash if user else None):
        raise ApiError(
            401,
            "invalid_credentials",
            "Email or password is incorrect",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token, expires_in = create_access_token(user.id)
    return Token(access_token=token, expires_in=expires_in)


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> User:
    return user
