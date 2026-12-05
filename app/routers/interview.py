from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status

from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.repositories.interview_attempt_repository import get_attempt
from app.repositories.interview_repository import (
    create_interview,
    delete_interview,
    get_user_interview_summaries,
)
from app.dependencies import get_current_user
from app.models.user import UserModel
from app.schemas.interview import (
    InterviewAnswerRequest,
    InterviewDetail,
    InterviewStartResponse,
    InterviewResultResponse,
    InterviewSummary,
)
from app.services.resume_parser import extract_text_from_pdf
from app.services.interview_attempt_service import (
    create_new_attempt,
    evaluate_attempt,
    get_attempt_result,
    load_attempt_detail,
    save_attempt_answer,
)


router = APIRouter(
    prefix="/interview",
    tags=["interview"]
)

@router.get(
    "/",
    response_model=list[InterviewSummary],
)
async def list_interviews(
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    summaries = await get_user_interview_summaries(
        db=db,
        user_id=current_user.user_id,
    )

    return [
        InterviewSummary(
            interview_id=summary.interview_id,
            job_description=summary.job_description,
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
            best_score=summary.best_score,
            created_at=summary.created_at,
        )
        for summary in summaries
    ]

@router.post(
    "/start",
    response_model=InterviewStartResponse,
    status_code=status.HTTP_201_CREATED,
)
async def start_interview(
    resume: UploadFile = File(...),
    job_description: str = Form(...),
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if resume.content_type != "application/pdf":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid file type. Only PDF files are allowed.",
        )
    
    file_content = await resume.read()
    resume_text = extract_text_from_pdf(file_content)
    if not resume_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to extract text from the uploaded PDF.",
        )

    interview = create_interview(
        db=db,
        user_id=current_user.user_id,
        resume_text=resume_text,
        job_description=job_description,
    )

    # Saves the interview together with attempt 1. If question
    # generation fails, nothing is committed.
    questions = await create_new_attempt(
        db=db,
        interview=interview,
    )

    return InterviewStartResponse(
        interview_id=interview.interview_id,
        questions=questions,
    )

@router.post("/{interview_id}/answers")
async def submit_answer(
    interview_id: UUID,
    request: InterviewAnswerRequest,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await save_attempt_answer(
        db=db,
        interview_id=interview_id,
        user_id=current_user.user_id,
        request=request,
    )

@router.get(
    "/{interview_id}",
    response_model=InterviewDetail,
)
async def get_interview(
    interview_id: UUID,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await load_attempt_detail(
        db=db,
        interview_id=interview_id,
        user_id=current_user.user_id,
    )

@router.delete(
    "/{interview_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def remove_interview(
    interview_id: UUID,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    deleted = await delete_interview(
        db=db,
        interview_id=interview_id,
        user_id=current_user.user_id,
    )

    if not deleted:
        raise HTTPException(
            status_code=404,
            detail="Interview not found.",
        )


@router.post(
    "/{interview_id}/submit",
    response_model=InterviewResultResponse
)
async def submit_interview(
    interview_id: UUID,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await evaluate_attempt(
        db=db,
        interview_id=interview_id,
        user_id=current_user.user_id,
    )

@router.get(
    "/{interview_id}/result",
    response_model=InterviewResultResponse,
)
async def get_interview_result(
    interview_id: UUID,
    current_user: UserModel = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    attempt = await get_attempt(
        db=db,
        interview_id=interview_id,
        user_id=current_user.user_id,
    )

    return get_attempt_result(attempt)