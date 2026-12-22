from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import hash_password, verify_password
from app.db.models.user import User, normalize_email
from app.modules.auth.schemas import UserRegisterRequest

# Dummy Argon2id hash verified on unknown-email logins to keep timing consistent.
_DUMMY_PASSWORD_HASH = hash_password("wandera-timing-defense-placeholder")


class EmailAlreadyRegisteredError(Exception):
    """Raised when registering an email that already exists."""


class InvalidCredentialsError(Exception):
    """Raised when login email or password is invalid."""


class InactiveAccountError(Exception):
    """Raised when credentials are valid but the account is inactive."""


def register_user(db: Session, *, payload: UserRegisterRequest) -> User:
    """Create a new active user with an Argon2id password hash.

    Relies on the database unique index ``uq_users_email_lower`` so concurrent
    duplicate registrations fail cleanly with ``EmailAlreadyRegisteredError``.
    """
    normalized_email = normalize_email(str(payload.email))
    user = User(
        email=normalized_email,
        password_hash=hash_password(payload.password),
        display_name=payload.display_name,
        is_active=True,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise EmailAlreadyRegisteredError("Email is already registered") from exc

    db.refresh(user)
    return user


def authenticate_user(db: Session, *, email: str, password: str) -> User:
    """Authenticate an active user by email and password."""
    normalized_email = normalize_email(email)
    stmt = select(User).where(func.lower(User.email) == normalized_email)
    user = db.execute(stmt).scalar_one_or_none()

    if user is None:
        verify_password(password, _DUMMY_PASSWORD_HASH)
        raise InvalidCredentialsError("Invalid email or password")

    if not verify_password(password, user.password_hash):
        raise InvalidCredentialsError("Invalid email or password")

    if not user.is_active:
        raise InactiveAccountError("Account is inactive")

    return user
