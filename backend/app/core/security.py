from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from app.core.config import settings

MIN_JWT_SECRET_LENGTH = 32
JWT_ALGORITHM = "HS256"

# Explicit Argon2id with argon2-cffi's recommended defaults.
_password_hasher = PasswordHasher(type=Type.ID)


class InvalidTokenError(Exception):
    """Raised when a JWT access token is malformed, expired, or invalid."""


def _require_jwt_secret() -> str:
    secret = settings.jwt_secret_key.strip()
    if len(secret) < MIN_JWT_SECRET_LENGTH:
        raise RuntimeError(
            "JWT_SECRET_KEY is missing or insecure "
            f"(must be at least {MIN_JWT_SECRET_LENGTH} characters)."
        )
    return secret


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_access_token(
    subject: uuid.UUID,
    *,
    expires_delta: timedelta | None = None,
) -> tuple[str, int]:
    """Create a signed HS256 JWT access token.

    Returns ``(token, expires_in_seconds)``.
    """
    secret = _require_jwt_secret()
    now = datetime.now(timezone.utc)
    delta = (
        expires_delta
        if expires_delta is not None
        else timedelta(minutes=settings.jwt_access_token_expire_minutes)
    )
    expire = now + delta

    payload = {
        "sub": str(subject),
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }
    token = jwt.encode(payload, secret, algorithm=JWT_ALGORITHM)
    return token, int(delta.total_seconds())


def decode_access_token(token: str) -> uuid.UUID:
    """Validate a signed HS256 JWT and return its UUID subject."""
    secret = _require_jwt_secret()
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[JWT_ALGORITHM],
            options={"require": ["sub", "iat", "exp"]},
        )
    except jwt.PyJWTError as exc:
        raise InvalidTokenError("Invalid or expired token") from exc

    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub:
        raise InvalidTokenError("Invalid token subject")

    try:
        return uuid.UUID(sub)
    except ValueError as exc:
        raise InvalidTokenError("Invalid token subject") from exc
