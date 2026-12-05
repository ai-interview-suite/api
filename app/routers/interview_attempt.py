from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models.user import UserModel
from app.repositories.interview_attempt_repository import (
    delete_attempt,
    get_attempt,
    get_attempt_summaries,
)
from app.schemas.interview import (
    InterviewAnswerRequest,
    InterviewAttemptSummary,
    InterviewDetail,
    InterviewResultResponse,
    InterviewRetakeRequest,
    InterviewStartResponse,
)
from app.services.interview_attempt_service import (
    create_new_attempt,
    evaluate_attempt,
    get_attempt_result,
    load_attempt_detail,
    save_attempt_answer,
)


router = APIRouter(
    prefix="/interview/{interview_id}/attempt",
    tags=["interview attempts"],
)


@router.get(
    "",
    response_model=list[InterviewAttemptSummary],
)
async def list_attempts(
    interview_id: UUID,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    summaries = await get_attempt_summaries(
        db=db,
        interview_id=interview_id,
        user_id=current_user.user_id,
    )

    # Every interview has at least one attempt.
    if not summaries:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Interview not found.",
        )

    return [
        InterviewAttemptSummary(
            attempt_number=summary.attempt_number,
            status=summary.status.value,
            total_questions=summary.total_questions,
            answered_questions=summary.answered_questions,
            overall_score=summary.overall_score,
            recommendation=(
                summary.recommendation.value
                if summary.recommendation is not None
                else None
            ),
            created_at=summary.created_at,
            completed_at=summary.completed_at,
        )
        for summary in summaries
    ]


@router.get(
    "/{attempt_number}",
    response_model=InterviewDetail,
)
async def get_attempt_detail(
    interview_id: UUID,
    attempt_number: int,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """One attempt's questions with its saved answers. Works for any
    attempt, finished or not, so an older unfinished attempt can be
    continued."""

    return await load_attempt_detail(
        db=db,
        interview_id=interview_id,
        user_id=current_user.user_id,
        attempt_number=attempt_number,
    )


@router.post("/{attempt_number}/answers")
async def submit_attempt_answer(
    interview_id: UUID,
    attempt_number: int,
    request: InterviewAnswerRequest,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Save one answer on any unfinished attempt, not only the latest."""

    return await save_attempt_answer(
        db=db,
        interview_id=interview_id,
        user_id=current_user.user_id,
        request=request,
        attempt_number=attempt_number,
    )


@router.post(
    "/{attempt_number}/submit",
    response_model=InterviewResultResponse,
)
async def submit_attempt(
    interview_id: UUID,
    attempt_number: int,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Evaluate any unfinished attempt, not only the latest."""

    return await evaluate_attempt(
        db=db,
        interview_id=interview_id,
        user_id=current_user.user_id,
        attempt_number=attempt_number,
    )


@router.get(
    "/{attempt_number}/result",
    response_model=InterviewResultResponse,
)
async def get_attempt_report(
    interview_id: UUID,
    attempt_number: int,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    attempt = await get_attempt(
        db=db,
        interview_id=interview_id,
        user_id=current_user.user_id,
        attempt_number=attempt_number,
    )

    return get_attempt_result(attempt)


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
    attempt = await get_attempt(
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


@router.delete(
    "/{attempt_number}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_attempt(
    interview_id: UUID,
    attempt_number: int,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        await delete_attempt(
            db=db,
            interview_id=interview_id,
            user_id=current_user.user_id,
            attempt_number=attempt_number,
        )
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        )
