import pytest

from app.schemas.interview import (
    Difficulty,
    InterviewQuestion,
    QuestionCategory,
)
from app.services import ai_service
from app.services.exceptions import (
    AIResponseValidationError,
    AIServiceUnavailableError,
)


class FakeStructuredLLM:
    """Stands in for get_llm().with_structured_output(...).

    Records the messages it is called with, then either raises
    `error` or returns `result`, without calling OpenRouter.
    """

    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.messages = None

    def with_structured_output(self, *args, **kwargs):
        return self

    async def ainvoke(self, messages):
        self.messages = messages
        if self.error is not None:
            raise self.error
        return self.result


QUESTIONS = [
    InterviewQuestion(
        id=1,
        question="Explain dependency injection in FastAPI.",
        category=QuestionCategory.TECHNICAL,
        difficulty=Difficulty.MEDIUM,
        expected_topics=["Depends"],
    ),
]


async def evaluate():
    return await ai_service.evaluate_interview(
        resume_text="Python developer.",
        job_description="Python backend developer.",
        questions=QUESTIONS,
        answers={1: "FastAPI uses Depends for dependency injection."},
    )


async def test_evaluate_interview_sends_answers_to_ai(monkeypatch):
    fake = FakeStructuredLLM(error=RuntimeError("Provider is down."))
    monkeypatch.setattr(ai_service, "get_llm", lambda: fake)

    with pytest.raises(AIServiceUnavailableError):
        await evaluate()

    user_prompt = fake.messages[-1].content

    assert "FastAPI uses Depends for dependency injection." in user_prompt


async def test_evaluate_interview_rejects_invalid_ai_output(monkeypatch):
    fake = FakeStructuredLLM(
        result={
            "raw": None,
            "parsed": None,
            "parsing_error": ValueError("Not valid JSON."),
        }
    )
    monkeypatch.setattr(ai_service, "get_llm", lambda: fake)

    with pytest.raises(AIResponseValidationError):
        await evaluate()
