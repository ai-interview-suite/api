from sqlalchemy.ext.asyncio import AsyncSession

from app.models.interview import InterviewModel
from app.models.interview_attempt import (
    InterviewAttemptModel,
    InterviewStatus,
)
from app.models.question import QuestionModel
from app.schemas.interview import InterviewQuestion


def _build_questions(
    questions: list[InterviewQuestion],
) -> list[QuestionModel]:
    """Question rows for a new attempt. The API's question id is
    stored as the position."""

    return [
        QuestionModel(
            position=question.id,
            question=question.question,
            category=question.category,
            difficulty=question.difficulty,
            expected_topics=question.expected_topics,
        )
        for question in questions
    ]


async def create_attempt(
    db: AsyncSession,
    interview: InterviewModel,
    previous: InterviewAttemptModel | None,
    questions: list[InterviewQuestion],
) -> InterviewAttemptModel:
    """Save the interview's next attempt with the given questions:
    attempt 1 when there is no previous attempt. A new interview that
    is not saved yet is saved with it, in the same commit. If another
    attempt took the same number first, the unique (interview_id,
    attempt_number) constraint raises IntegrityError; the caller
    handles it."""

    attempt = InterviewAttemptModel(
        interview=interview,
        attempt_number=(
            1 if previous is None else previous.attempt_number + 1
        ),
        status=InterviewStatus.IN_PROGRESS,
        questions=_build_questions(questions),
    )

    db.add(attempt)
    await db.commit()

    return attempt
