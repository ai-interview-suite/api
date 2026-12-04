from uuid import UUID

from sqlalchemy import Row, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager, selectinload

from app.models.answer import AnswerModel
from app.models.interview import InterviewModel
from app.models.interview_attempt import (
    InterviewAttemptModel,
    InterviewStatus,
)
from app.models.interview_attempt_evaluation import (
    InterviewAttemptEvaluationModel,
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


async def get_attempt(
    db: AsyncSession,
    interview_id: UUID,
    user_id: UUID,
    attempt_number: int | None = None,
) -> InterviewAttemptModel | None:
    """An attempt of the user's interview (the latest when
    attempt_number is None), with everything needed to show, answer
    or evaluate it. None if the user has no such attempt."""

    query = (
        select(InterviewAttemptModel)
        .join(InterviewAttemptModel.interview)
        .where(
            InterviewModel.interview_id == interview_id,
            InterviewModel.user_id == user_id,
        )
        .options(
            contains_eager(InterviewAttemptModel.interview),
            selectinload(InterviewAttemptModel.questions)
            .selectinload(QuestionModel.answer)
            .selectinload(AnswerModel.evaluation),
            selectinload(InterviewAttemptModel.evaluation),
        )
    )

    if attempt_number is None:
        query = query.order_by(
            InterviewAttemptModel.attempt_number.desc()
        ).limit(1)
    else:
        query = query.where(
            InterviewAttemptModel.attempt_number == attempt_number
        )

    result = await db.execute(query)

    return result.scalar_one_or_none()


async def get_attempt_summaries(
    db: AsyncSession,
    interview_id: UUID,
    user_id: UUID,
) -> list[Row]:
    """One row per attempt of the user's interview, newest first.
    Empty if the user has no such interview."""

    total_questions = (
        select(func.count())
        .where(
            QuestionModel.interview_attempt_id
            == InterviewAttemptModel.interview_attempt_id
        )
        .correlate(InterviewAttemptModel)
        .scalar_subquery()
    )

    answered_questions = (
        select(func.count())
        .select_from(AnswerModel)
        .join(AnswerModel.question)
        .where(
            QuestionModel.interview_attempt_id
            == InterviewAttemptModel.interview_attempt_id
        )
        .correlate(InterviewAttemptModel)
        .scalar_subquery()
    )

    result = await db.execute(
        select(
            InterviewAttemptModel.attempt_number,
            InterviewAttemptModel.status,
            total_questions.label("total_questions"),
            answered_questions.label("answered_questions"),
            InterviewAttemptEvaluationModel.overall_score,
            InterviewAttemptEvaluationModel.recommendation,
            InterviewAttemptModel.created_at,
            InterviewAttemptModel.completed_at,
        )
        .join(InterviewAttemptModel.interview)
        .outerjoin(InterviewAttemptModel.evaluation)
        .where(
            InterviewModel.interview_id == interview_id,
            InterviewModel.user_id == user_id,
        )
        .order_by(InterviewAttemptModel.attempt_number.desc())
    )

    return list(result.all())


async def delete_attempt(
    db: AsyncSession,
    interview_id: UUID,
    user_id: UUID,
    attempt_number: int,
) -> None:
    """Delete an attempt of the user's interview. Its questions, answers
    and evaluations go with it through ON DELETE CASCADE. Raises
    LookupError if there is no such attempt, and ValueError if it is
    the interview's only one: an interview always keeps an attempt."""

    # Lock the interview, so two deletes can't remove its last two
    # attempts at the same time.
    interview = await db.scalar(
        select(InterviewModel)
        .where(
            InterviewModel.interview_id == interview_id,
            InterviewModel.user_id == user_id,
        )
        .with_for_update()
    )

    if interview is None:
        raise LookupError("Interview not found.")

    numbers = (
        await db.scalars(
            select(InterviewAttemptModel.attempt_number).where(
                InterviewAttemptModel.interview_id == interview_id
            )
        )
    ).all()

    if attempt_number not in numbers:
        raise LookupError("Attempt not found.")

    if len(numbers) == 1:
        raise ValueError(
            "An interview needs at least one attempt. "
            "Delete the interview instead."
        )

    await db.execute(
        delete(InterviewAttemptModel).where(
            InterviewAttemptModel.interview_id == interview_id,
            InterviewAttemptModel.attempt_number == attempt_number,
        )
    )
    await db.commit()
