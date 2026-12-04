from uuid import UUID

import pytest
from sqlalchemy import func, select, update

from app.models.interview_attempt import (
    InterviewAttemptModel,
    InterviewStatus,
)
from app.models.question import QuestionModel
from app.models.user import UserModel
from app.schemas.interview import InterviewQuestionsResponse
from app.services import interview_attempt_service
from app.services.exceptions import AIServiceUnavailableError
from tests.test_interview_api import (
    create_test_interview,
    get_saved_answers,
    make_five_questions,
)


def make_new_questions() -> InterviewQuestionsResponse:
    """Five questions that differ from make_five_questions()."""

    questions = make_five_questions().questions

    return InterviewQuestionsResponse(
        questions=[
            question.model_copy(
                update={"question": f"New: {question.question}"}
            )
            for question in questions
        ]
    )


async def complete_latest_attempt(session, interview_id: UUID) -> None:
    await session.execute(
        update(InterviewAttemptModel)
        .where(InterviewAttemptModel.interview_id == interview_id)
        .values(status=InterviewStatus.COMPLETED)
    )
    await session.commit()


async def get_attempts(session, interview_id: UUID) -> list[tuple[int, str]]:
    """(attempt_number, status) of each attempt, oldest first."""

    result = await session.execute(
        select(
            InterviewAttemptModel.attempt_number,
            InterviewAttemptModel.status,
        )
        .where(InterviewAttemptModel.interview_id == interview_id)
        .order_by(InterviewAttemptModel.attempt_number)
    )

    return [(number, status.value) for number, status in result.all()]


async def get_question_texts(
    session,
    interview_id: UUID,
    attempt_number: int,
) -> list[str]:
    result = await session.execute(
        select(QuestionModel.question)
        .join(QuestionModel.interview_attempt)
        .where(
            InterviewAttemptModel.interview_id == interview_id,
            InterviewAttemptModel.attempt_number == attempt_number,
        )
        .order_by(QuestionModel.position)
    )

    return list(result.scalars().all())


@pytest.mark.asyncio
async def test_retake_with_same_questions(
    client,
    test_session,
    test_user_id,
):
    interview = await create_test_interview(test_session, test_user_id)
    await client.post(
        f"/interview/{interview.interview_id}/answers",
        json={"question_id": 1, "answer": "FastAPI uses Depends."},
    )
    await complete_latest_attempt(test_session, interview.interview_id)

    response = await client.post(
        f"/interview/{interview.interview_id}/attempt",
        json={"question_source": "same"},
    )

    assert response.status_code == 201

    original = make_five_questions().questions
    body = response.json()

    assert body["interview_id"] == str(interview.interview_id)
    assert body["questions"] == [
        question.model_dump(mode="json") for question in original
    ]

    assert await get_attempts(test_session, interview.interview_id) == [
        (1, "completed"),
        (2, "in_progress"),
    ]
    assert await get_question_texts(
        test_session, interview.interview_id, 2
    ) == [question.question for question in original]

    # The session now shows attempt 2, which starts without answers.
    detail = (await client.get(f"/interview/{interview.interview_id}")).json()

    assert detail["completed"] is False
    assert detail["total_questions"] == 5
    assert detail["answered_questions"] == 0


@pytest.mark.asyncio
async def test_retake_with_new_questions(
    client,
    test_session,
    test_user_id,
    monkeypatch,
):
    async def fake_generate_questions(
        resume_text: str,
        job_description: str,
    ) -> InterviewQuestionsResponse:
        # Generated from what was saved with the interview.
        assert resume_text == "Python developer."
        assert job_description == "Python backend developer."

        return make_new_questions()

    monkeypatch.setattr(
        interview_attempt_service,
        "generate_interview_questions",
        fake_generate_questions,
    )

    interview = await create_test_interview(test_session, test_user_id)
    await complete_latest_attempt(test_session, interview.interview_id)

    response = await client.post(
        f"/interview/{interview.interview_id}/attempt",
        json={"question_source": "new"},
    )

    assert response.status_code == 201

    new_texts = [
        question.question for question in make_new_questions().questions
    ]

    assert [item["question"] for item in response.json()["questions"]] == (
        new_texts
    )
    assert await get_question_texts(
        test_session, interview.interview_id, 2
    ) == new_texts
    # Attempt 1 keeps its own questions.
    assert await get_question_texts(
        test_session, interview.interview_id, 1
    ) == [question.question for question in make_five_questions().questions]


@pytest.mark.asyncio
async def test_retake_during_an_attempt_starts_empty(
    client,
    test_session,
    test_user_id,
):
    interview = await create_test_interview(test_session, test_user_id)
    await client.post(
        f"/interview/{interview.interview_id}/answers",
        json={"question_id": 1, "answer": "FastAPI uses Depends."},
    )

    response = await client.post(
        f"/interview/{interview.interview_id}/attempt",
        json={"question_source": "same"},
    )

    assert response.status_code == 201

    # The unfinished attempt is left as it was.
    assert await get_attempts(test_session, interview.interview_id) == [
        (1, "in_progress"),
        (2, "in_progress"),
    ]
    assert await get_saved_answers(test_session, interview.interview_id) == {
        1: "FastAPI uses Depends.",
    }

    detail = (await client.get(f"/interview/{interview.interview_id}")).json()

    assert detail["answered_questions"] == 0
    assert all(item["answer"] is None for item in detail["questions"])


@pytest.mark.asyncio
async def test_list_shows_the_new_attempt(
    client,
    test_session,
    test_user_id,
):
    interview = await create_test_interview(test_session, test_user_id)
    await complete_latest_attempt(test_session, interview.interview_id)

    await client.post(
        f"/interview/{interview.interview_id}/attempt",
        json={"question_source": "same"},
    )

    body = (await client.get("/interview/")).json()

    assert len(body) == 1
    assert body[0]["status"] == "in_progress"
    assert body[0]["total_questions"] == 5
    assert body[0]["answered_questions"] == 0
    assert body[0]["overall_score"] is None


@pytest.mark.asyncio
async def test_ai_failure_does_not_create_attempt(
    client,
    test_session,
    test_user_id,
    monkeypatch,
):
    async def fake_generate_questions(
        resume_text: str,
        job_description: str,
    ):
        raise AIServiceUnavailableError("Simulated provider failure.")

    monkeypatch.setattr(
        interview_attempt_service,
        "generate_interview_questions",
        fake_generate_questions,
    )

    interview = await create_test_interview(test_session, test_user_id)

    response = await client.post(
        f"/interview/{interview.interview_id}/attempt",
        json={"question_source": "new"},
    )

    assert response.status_code == 503
    assert await get_attempts(test_session, interview.interview_id) == [
        (1, "in_progress"),
    ]


@pytest.mark.asyncio
async def test_retake_of_another_user_interview_is_not_found(
    client,
    test_session,
):
    other_user = UserModel(
        email="retake-other@example.com",
        password_hash="$2b$12$test-placeholder",
    )
    test_session.add(other_user)
    await test_session.commit()

    interview = await create_test_interview(test_session, other_user.user_id)

    response = await client.post(
        f"/interview/{interview.interview_id}/attempt",
        json={"question_source": "same"},
    )

    assert response.status_code == 404

    count = await test_session.scalar(
        select(func.count()).select_from(InterviewAttemptModel)
    )

    assert count == 1


@pytest.mark.asyncio
async def test_retake_rejects_unknown_question_source(
    client,
    test_session,
    test_user_id,
):
    interview = await create_test_interview(test_session, test_user_id)

    response = await client.post(
        f"/interview/{interview.interview_id}/attempt",
        json={"question_source": "random"},
    )

    assert response.status_code == 422
