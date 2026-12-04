from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.interview import InterviewModel
from app.models.interview_attempt import InterviewAttemptModel, InterviewStatus
from app.repositories.interview_attempt_repository import create_attempt
from app.schemas.interview import (
    InterviewQuestion,
    InterviewResultResponse,
    QuestionSource,
)
from app.services.ai_service import generate_interview_questions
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
