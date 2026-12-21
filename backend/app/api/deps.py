from fastapi import HTTPException, status

from app.db.models.user import User


def get_current_user() -> User:
    """Fail-closed authentication boundary until JWT auth is implemented."""
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
        headers={"WWW-Authenticate": "Bearer"},
    )
