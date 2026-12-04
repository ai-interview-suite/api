from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models.user import UserModel
from app.repositories.interview_repository import get_latest_attempt
from app.schemas.interview import (
    InterviewRetakeRequest,
    InterviewStartResponse,
)
from app.services.interview_attempt_service import create_new_attempt


router = APIRouter(
    prefix="/interview/{interview_id}/attempt",
    tags=["interview attempts"],
)


@router.post(
    "",
    response_model=InterviewStartResponse,
    status_code=status.HTTP_201_CREATED,
)
async def retake_interview(
    interview_id: UUID,
    request: InterviewRetakeRequest,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    attempt = await get_latest_attempt(
        db=db,
        interview_id=interview_id,
        user_id=current_user.user_id,
    )

    if attempt is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Interview not found.",
        )

    questions = await create_new_attempt(
        db=db,
        interview=attempt.interview,
        previous=attempt,
        question_source=request.question_source,
    )

    return InterviewStartResponse(
        interview_id=interview_id,
        questions=questions,
    )
