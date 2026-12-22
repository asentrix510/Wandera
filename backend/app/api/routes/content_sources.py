from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.models.user import User
from app.db.session import get_db
from app.modules.content.dispatcher import enqueue_content_source_processing
from app.modules.content.schemas import (
    MAX_IDEMPOTENCY_KEY_LENGTH,
    ContentSourceCreate,
    ContentSourceListResponse,
    ContentSourceResponse,
)
from app.modules.content.service import (
    create_content_source,
    get_content_source,
    list_content_sources,
)

router = APIRouter(prefix="/content-sources", tags=["content-sources"])


def _validate_idempotency_key(raw_key: str) -> str:
    cleaned = raw_key.strip()
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Idempotency-Key header cannot be empty",
        )
    if len(cleaned) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Idempotency-Key header cannot exceed {MAX_IDEMPOTENCY_KEY_LENGTH} characters",
        )
    return cleaned


@router.post(
    "",
    response_model=ContentSourceResponse,
    status_code=status.HTTP_201_CREATED,
)
def submit_content_source(
    payload: ContentSourceCreate,
    response: Response,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ContentSourceResponse:
    key = _validate_idempotency_key(idempotency_key)
    try:
        source, created = create_content_source(
            db,
            user_id=current_user.id,
            idempotency_key=key,
            payload=payload,
        )
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to store content source",
        ) from None

    if created:
        # Dispatch only after PostgreSQL commit completes. If Redis is down,
        # the source stays persisted with status='pending' for later retry.
        enqueue_content_source_processing(source.id)
    else:
        response.status_code = status.HTTP_200_OK

    return ContentSourceResponse.model_validate(source)


@router.get("", response_model=ContentSourceListResponse)
def list_user_content_sources(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ContentSourceListResponse:
    try:
        items, total = list_content_sources(
            db,
            user_id=current_user.id,
            limit=limit,
            offset=offset,
        )
    except SQLAlchemyError:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve content sources",
        ) from None

    return ContentSourceListResponse(
        items=[ContentSourceResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{source_id}", response_model=ContentSourceResponse)
def get_user_content_source(
    source_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ContentSourceResponse:
    try:
        source = get_content_source(
            db,
            user_id=current_user.id,
            source_id=source_id,
        )
    except SQLAlchemyError:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve content source",
        ) from None

    if source is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Content source not found",
        )

    return ContentSourceResponse.model_validate(source)
