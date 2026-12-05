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
from app.services import interview_attempt_service, interview_completion
from app.services.exceptions import AIServiceUnavailableError
from tests.test_interview_api import (
    create_test_interview,
    get_saved_answers,
    make_evaluations,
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


async def answer_and_submit(client, interview_id: UUID, monkeypatch) -> None:
    """Answer all five questions of the latest attempt and submit it,
    with a fake evaluation that scores 75."""

    for question_id in range(1, 6):
        await client.post(
            f"/interview/{interview_id}/answers",
            json={"question_id": question_id, "answer": f"Answer {question_id}."},
        )

    async def fake_evaluate(resume_text, job_description, questions, answers):
        return make_evaluations([question.id for question in questions])

    monkeypatch.setattr(interview_completion, "evaluate_interview", fake_evaluate)

    response = await client.post(f"/interview/{interview_id}/submit")

    assert response.status_code == 200


@pytest.mark.asyncio
async def test_list_attempts_newest_first(
    client,
    test_session,
    test_user_id,
    monkeypatch,
):
    interview = await create_test_interview(test_session, test_user_id)
    await answer_and_submit(client, interview.interview_id, monkeypatch)

    await client.post(
        f"/interview/{interview.interview_id}/attempt",
        json={"question_source": "same"},
    )
    await client.post(
        f"/interview/{interview.interview_id}/answers",
        json={"question_id": 1, "answer": "Second try."},
    )

    response = await client.get(f"/interview/{interview.interview_id}/attempt")

    assert response.status_code == 200

    second, first = response.json()

    assert second["attempt_number"] == 2
    assert second["status"] == "in_progress"
    assert second["answered_questions"] == 1
    assert second["total_questions"] == 5
    assert second["overall_score"] is None
    assert second["completed_at"] is None

    assert first["attempt_number"] == 1
    assert first["status"] == "completed"
    assert first["answered_questions"] == 5
    assert first["overall_score"] == 75
    assert first["recommendation"] == "good"
    assert first["completed_at"] is not None


@pytest.mark.asyncio
async def test_list_attempts_of_another_user_is_not_found(
    client,
    test_session,
):
    other_user = UserModel(
        email="attempts-other@example.com",
        password_hash="$2b$12$test-placeholder",
    )
    test_session.add(other_user)
    await test_session.commit()

    interview = await create_test_interview(test_session, other_user.user_id)

    response = await client.get(f"/interview/{interview.interview_id}/attempt")

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_result_of_an_earlier_attempt(
    client,
    test_session,
    test_user_id,
    monkeypatch,
):
    interview = await create_test_interview(test_session, test_user_id)
    await answer_and_submit(client, interview.interview_id, monkeypatch)

    await client.post(
        f"/interview/{interview.interview_id}/attempt",
        json={"question_source": "same"},
    )

    response = await client.get(
        f"/interview/{interview.interview_id}/attempt/1/result"
    )

    assert response.status_code == 200

    report = response.json()

    assert report["attempt_number"] == 1
    assert report["overall_score"] == 75
    assert len(report["question_results"]) == 5

    # The report carries the question and the user's own answer.
    first = report["question_results"][0]
    assert first["question"] == make_five_questions().questions[0].question
    assert first["answer"] == "Answer 1."

    # Attempt 2 is not finished, and attempt 3 does not exist.
    unfinished = await client.get(
        f"/interview/{interview.interview_id}/attempt/2/result"
    )
    missing = await client.get(
        f"/interview/{interview.interview_id}/attempt/3/result"
    )

    assert unfinished.status_code == 409
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_list_shows_attempt_number_and_best_score(
    client,
    test_session,
    test_user_id,
    monkeypatch,
):
    interview = await create_test_interview(test_session, test_user_id)

    before = (await client.get("/interview/")).json()[0]

    assert before["attempt_number"] == 1
    assert before["best_score"] is None

    await answer_and_submit(client, interview.interview_id, monkeypatch)
    await client.post(
        f"/interview/{interview.interview_id}/attempt",
        json={"question_source": "same"},
    )

    after = (await client.get("/interview/")).json()[0]

    # The card describes attempt 2, but keeps attempt 1's score as best.
    assert after["attempt_number"] == 2
    assert after["status"] == "in_progress"
    assert after["overall_score"] is None
    assert after["best_score"] == 75


async def count_rows(session, model) -> int:
    return await session.scalar(select(func.count()).select_from(model))


@pytest.mark.asyncio
async def test_delete_an_earlier_attempt(
    client,
    test_session,
    test_user_id,
    monkeypatch,
):
    interview = await create_test_interview(test_session, test_user_id)
    await answer_and_submit(client, interview.interview_id, monkeypatch)
    await client.post(
        f"/interview/{interview.interview_id}/attempt",
        json={"question_source": "same"},
    )

    response = await client.delete(
        f"/interview/{interview.interview_id}/attempt/1"
    )

    assert response.status_code == 204
    assert await get_attempts(test_session, interview.interview_id) == [
        (2, "in_progress"),
    ]
    # Its questions, answers and evaluations went with it.
    assert await count_rows(test_session, QuestionModel) == 5
    assert await get_saved_answers(test_session, interview.interview_id) == {}

    summary = (await client.get("/interview/")).json()[0]

    assert summary["best_score"] is None


@pytest.mark.asyncio
async def test_delete_latest_attempt_makes_previous_current(
    client,
    test_session,
    test_user_id,
    monkeypatch,
):
    interview = await create_test_interview(test_session, test_user_id)
    await answer_and_submit(client, interview.interview_id, monkeypatch)
    await client.post(
        f"/interview/{interview.interview_id}/attempt",
        json={"question_source": "same"},
    )

    response = await client.delete(
        f"/interview/{interview.interview_id}/attempt/2"
    )

    assert response.status_code == 204

    detail = (await client.get(f"/interview/{interview.interview_id}")).json()
    result = await client.get(f"/interview/{interview.interview_id}/result")

    assert detail["completed"] is True
    assert result.json()["attempt_number"] == 1

    # The next retake takes the freed number again.
    retake = await client.post(
        f"/interview/{interview.interview_id}/attempt",
        json={"question_source": "same"},
    )

    assert retake.status_code == 201
    assert await get_attempts(test_session, interview.interview_id) == [
        (1, "completed"),
        (2, "in_progress"),
    ]


@pytest.mark.asyncio
async def test_cannot_delete_the_only_attempt(
    client,
    test_session,
    test_user_id,
):
    interview = await create_test_interview(test_session, test_user_id)

    response = await client.delete(
        f"/interview/{interview.interview_id}/attempt/1"
    )

    assert response.status_code == 409
    assert await get_attempts(test_session, interview.interview_id) == [
        (1, "in_progress"),
    ]


@pytest.mark.asyncio
async def test_delete_missing_or_foreign_attempt_is_not_found(
    client,
    test_session,
    test_user_id,
):
    other_user = UserModel(
        email="delete-attempt-other@example.com",
        password_hash="$2b$12$test-placeholder",
    )
    test_session.add(other_user)
    await test_session.commit()

    own = await create_test_interview(test_session, test_user_id)
    foreign = await create_test_interview(test_session, other_user.user_id)
    await client.post(
        f"/interview/{foreign.interview_id}/attempt",
        json={"question_source": "same"},
    )

    missing = await client.delete(f"/interview/{own.interview_id}/attempt/5")
    not_yours = await client.delete(
        f"/interview/{foreign.interview_id}/attempt/1"
    )

    assert missing.status_code == 404
    assert not_yours.status_code == 404
    assert await get_attempts(test_session, foreign.interview_id) == [
        (1, "in_progress"),
    ]


@pytest.mark.asyncio
async def test_detail_of_an_unfinished_earlier_attempt(
    client,
    test_session,
    test_user_id,
):
    interview = await create_test_interview(test_session, test_user_id)
    await client.post(
        f"/interview/{interview.interview_id}/answers",
        json={"question_id": 1, "answer": "FastAPI uses Depends."},
    )
    await client.post(
        f"/interview/{interview.interview_id}/attempt",
        json={"question_source": "same"},
    )

    response = await client.get(
        f"/interview/{interview.interview_id}/attempt/1"
    )

    assert response.status_code == 200

    detail = response.json()

    # Attempt 1 keeps its answer even though attempt 2 is now current.
    assert detail["completed"] is False
    assert detail["total_questions"] == 5
    assert detail["answered_questions"] == 1
    assert [item["answer"] for item in detail["questions"]] == [
        "FastAPI uses Depends.",
        None,
        None,
        None,
        None,
    ]

    latest = (
        await client.get(f"/interview/{interview.interview_id}/attempt/2")
    ).json()

    assert latest["answered_questions"] == 0


@pytest.mark.asyncio
async def test_detail_of_missing_or_foreign_attempt_is_not_found(
    client,
    test_session,
    test_user_id,
):
    other_user = UserModel(
        email="detail-attempt-other@example.com",
        password_hash="$2b$12$test-placeholder",
    )
    test_session.add(other_user)
    await test_session.commit()

    own = await create_test_interview(test_session, test_user_id)
    foreign = await create_test_interview(test_session, other_user.user_id)

    missing = await client.get(f"/interview/{own.interview_id}/attempt/5")
    not_yours = await client.get(
        f"/interview/{foreign.interview_id}/attempt/1"
    )

    assert missing.status_code == 404
    assert not_yours.status_code == 404


@pytest.mark.asyncio
async def test_continue_and_submit_an_earlier_attempt(
    client,
    test_session,
    test_user_id,
    monkeypatch,
):
    interview = await create_test_interview(test_session, test_user_id)
    base = f"/interview/{interview.interview_id}/attempt"
    await client.post(base, json={"question_source": "same"})

    # Attempt 2 is current; answer and submit attempt 1 instead.
    for question_id in range(1, 6):
        saved = await client.post(
            f"{base}/1/answers",
            json={"question_id": question_id, "answer": f"Old {question_id}."},
        )
        assert saved.status_code == 200

    async def fake_evaluate(resume_text, job_description, questions, answers):
        return make_evaluations([question.id for question in questions])

    monkeypatch.setattr(interview_completion, "evaluate_interview", fake_evaluate)

    response = await client.post(f"{base}/1/submit")

    assert response.status_code == 200
    assert response.json()["attempt_number"] == 1
    assert response.json()["question_results"][0]["answer"] == "Old 1."

    # Attempt 2 is untouched and still current.
    assert await get_attempts(test_session, interview.interview_id) == [
        (1, "completed"),
        (2, "in_progress"),
    ]

    latest = (await client.get(f"/interview/{interview.interview_id}")).json()
    assert latest["answered_questions"] == 0

    # A completed attempt takes no more answers.
    late = await client.post(
        f"{base}/1/answers",
        json={"question_id": 1, "answer": "Too late."},
    )
    assert late.status_code == 400


@pytest.mark.asyncio
async def test_answer_or_submit_missing_attempt_is_not_found(
    client,
    test_session,
    test_user_id,
):
    interview = await create_test_interview(test_session, test_user_id)
    base = f"/interview/{interview.interview_id}/attempt/5"

    answer = await client.post(
        f"{base}/answers",
        json={"question_id": 1, "answer": "Hello."},
    )
    submit = await client.post(f"{base}/submit")

    assert answer.status_code == 404
    assert submit.status_code == 404
