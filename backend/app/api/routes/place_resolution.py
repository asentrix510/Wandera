from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.models.user import User
from app.db.session import get_db
from app.modules.resolution.confirmation_service import (
    CandidateNotFoundError,
    InvalidCandidateDataError,
    MentionNotFoundError,
    ResolutionConflictError,
    confirm_mention_candidate,
    get_mention_detail,
    list_pending_mentions,
    reject_mention,
)
from app.modules.resolution.schemas import (
    ConfirmResolutionRequest,
    PendingResolutionListResponse,
    PlaceMentionReviewResponse,
    ResolutionActionResponse,
)

router = APIRouter(prefix="/place-resolution", tags=["place-resolution"])


@router.get("/pending", response_model=PendingResolutionListResponse)
def list_pending_place_mentions(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PendingResolutionListResponse:
    try:
        items, total = list_pending_mentions(
            db,
            user_id=current_user.id,
            limit=limit,
            offset=offset,
        )
    except SQLAlchemyError:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve pending mentions",
        ) from None

    return PendingResolutionListResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{mention_id}", response_model=PlaceMentionReviewResponse)
def get_place_mention_detail(
    mention_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PlaceMentionReviewResponse:
    try:
        detail = get_mention_detail(
            db,
            user_id=current_user.id,
            mention_id=mention_id,
        )
    except SQLAlchemyError:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to retrieve mention details",
        ) from None

    if detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Place mention not found",
        )
    return detail


@router.post("/{mention_id}/confirm", response_model=ResolutionActionResponse)
def confirm_place_mention(
    mention_id: uuid.UUID,
    payload: ConfirmResolutionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ResolutionActionResponse:
    try:
        return confirm_mention_candidate(
            db,
            user_id=current_user.id,
            mention_id=mention_id,
            candidate_id=payload.candidate_id,
        )
    except MentionNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Place mention not found",
        ) from None
    except CandidateNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Candidate not found for this mention",
        ) from None
    except InvalidCandidateDataError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    except ResolutionConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from None
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to confirm candidate",
        ) from None


@router.post("/{mention_id}/reject", response_model=ResolutionActionResponse)
def reject_place_mention(
    mention_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ResolutionActionResponse:
    try:
        return reject_mention(
            db,
            user_id=current_user.id,
            mention_id=mention_id,
        )
    except MentionNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Place mention not found",
        ) from None
    except ResolutionConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from None
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to reject mention",
        ) from None
