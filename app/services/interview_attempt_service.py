from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.interview import InterviewModel
from app.models.interview_attempt import InterviewAttemptModel, InterviewStatus
from app.repositories.interview_attempt_repository import (
    create_attempt,
    get_attempt,
)
from app.repositories.interview_repository import save_answer
from app.schemas.interview import (
    InterviewAnswerRequest,
    InterviewDetail,
    InterviewQuestion,
    InterviewResultResponse,
    InterviewSessionQuestion,
    QuestionSource,
)
from app.services.ai_service import generate_interview_questions
from app.services.interview_completion import complete_interview
from app.services.result_service import build_result_report
from app.services.exceptions import (
    AIResponseValidationError,
    AIServiceUnavailableError,
)


async def generate_questions(
    resume_text: str,
    job_description: str,
) -> list[InterviewQuestion]:
    """Ask the AI for questions for a new attempt. AI failures become
    the HTTP errors every route returns for them."""

    try:
        generated = await generate_interview_questions(
            resume_text=resume_text,
            job_description=job_description,
        )
    except AIServiceUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI service is temporarily unavailable.",
        )
    except AIResponseValidationError:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI returned an invalid response.",
        )

    return generated.questions


def copy_questions(
    attempt: InterviewAttemptModel,
) -> list[InterviewQuestion]:
    """The attempt's questions, without answers, to ask again."""

    return [
        InterviewQuestion(
            id=question.position,
            question=question.question,
            category=question.category,
            difficulty=question.difficulty,
            expected_topics=question.expected_topics,
        )
        # Already ordered by position (see the relationship).
        for question in attempt.questions
    ]


async def create_new_attempt(
    db: AsyncSession,
    interview: InterviewModel,
    previous: InterviewAttemptModel | None = None,
    question_source: QuestionSource = QuestionSource.NEW,
) -> list[InterviewQuestion]:
    """Start the interview's next attempt and return its questions.
    No previous: attempt 1 with new questions. Otherwise SAME repeats
    previous's questions and NEW generates fresh ones."""

    if question_source == QuestionSource.SAME:
        if previous is None:
            raise ValueError("A first attempt has no questions to repeat.")
        questions = copy_questions(previous)
    else:
        questions = await generate_questions(
            resume_text=interview.resume_text,
            job_description=interview.job_description,
        )

    try:
        await create_attempt(
            db=db,
            interview=interview,
            previous=previous,
            questions=questions,
        )
    except IntegrityError:
        # Another retake of this interview started first.
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A new attempt has already been started.",
        )

    return questions


async def load_attempt_detail(
    db: AsyncSession,
    interview_id: UUID,
    user_id: UUID,
    attempt_number: int | None = None,
) -> InterviewDetail:
    """The questions of attempt_number, or of the latest attempt when
    None, with any saved answers, so it can be continued anywhere."""

    attempt = await get_attempt(
        db=db,
        interview_id=interview_id,
        user_id=user_id,
        attempt_number=attempt_number,
    )

    if attempt is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Interview not found.",
        )

    questions = [
        InterviewSessionQuestion(
            id=question.position,
            question=question.question,
            category=question.category,
            difficulty=question.difficulty,
            expected_topics=question.expected_topics,
            answer=(
                question.answer.answer
                if question.answer is not None
                else None
            ),
        )
        # Already ordered by position (see the relationship).
        for question in attempt.questions
    ]

    return InterviewDetail(
        interview_id=interview_id,
        total_questions=len(questions),
        answered_questions=sum(
            question.answer is not None
            for question in questions
        ),
        completed=attempt.status == InterviewStatus.COMPLETED,
        questions=questions,
    )


async def save_attempt_answer(
    db: AsyncSession,
    interview_id: UUID,
    user_id: UUID,
    request: InterviewAnswerRequest,
    attempt_number: int | None = None,
) -> dict:
    """Save one answer on attempt_number, or on the latest attempt
    when None. Returns the body both answer routes send back."""

    attempt = await get_attempt(
        db=db,
        interview_id=interview_id,
        user_id=user_id,
        attempt_number=attempt_number,
    )

    if attempt is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Interview not found.",
        )

    try:
        await save_answer(
            db=db,
            attempt=attempt,
            question_id=request.question_id,
            answer=request.answer,
        )
    except ValueError as exc:
        # Completed attempt, or a question_id not in it.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )

    return {
        "message": "Answer saved successfully.",
        "interview_id": interview_id,
        "question_id": request.question_id,
    }


async def evaluate_attempt(
    db: AsyncSession,
    interview_id: UUID,
    user_id: UUID,
    attempt_number: int | None = None,
) -> InterviewResultResponse:
    """Evaluate attempt_number, or the latest attempt when None, and
    return its result. complete_interview's errors become the HTTP
    errors both submit routes return."""

    try:
        return await complete_interview(
            db=db,
            interview_id=interview_id,
            user_id=user_id,
            attempt_number=attempt_number,
        )
    except LookupError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Interview not found.",
        )
    except ValueError as exc:
        # Some questions are still unanswered.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        )
    except AIServiceUnavailableError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI service is temporarily unavailable.",
        )
    except AIResponseValidationError:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="AI returned an invalid response.",
        )


def get_attempt_result(
    attempt: InterviewAttemptModel | None,
) -> InterviewResultResponse:
    """The report of a completed attempt, or the HTTP error for why
    there is none."""

    if attempt is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Interview not found.",
        )

    if attempt.status != InterviewStatus.COMPLETED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Interview has not been completed.",
        )

    if attempt.evaluation is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Interview result is unavailable.",
        )

    return build_result_report(attempt)
