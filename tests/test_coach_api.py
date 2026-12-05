import json
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

from app.agents import coach_graph as coach_graph_module
from app.agents.tools import compare_attempts, get_interview_report
from app.services.coach_service import get_history


class FakeLLM:
    """Stands in for get_llm(): returns the given replies in order and
    remembers the messages of every call. No network."""

    def __init__(self, replies: list[AIMessage | Exception]):
        self.replies = list(replies)
        self.calls: list[list[BaseMessage]] = []

    def bind_tools(self, tools):
        return self

    async def ainvoke(self, messages):
        self.calls.append(list(messages))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def use_fake_llm(monkeypatch, replies) -> FakeLLM:
    fake = FakeLLM(replies)
    monkeypatch.setattr(coach_graph_module, "get_llm", lambda: fake)
    return fake


def tool_call(name: str, args: dict | None = None) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args or {}, "id": f"call_{name}"}],
    )


@pytest.mark.asyncio
async def test_chat_runs_tool_then_replies(client, monkeypatch):
    fake = use_fake_llm(monkeypatch, [
        tool_call("list_my_interviews"),
        AIMessage(content="You have no interviews yet."),
    ])

    response = await client.post(
        "/coach/chat",
        json={"message": "How are my interviews going?"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["reply"] == "You have no interviews yet."
    assert body["thread_id"]

    # The second LLM call saw the tool's real result: the test user
    # has no interviews. It must be JSON text the model can read, not
    # an empty content list.
    assert len(fake.calls) == 2
    tool_result = fake.calls[1][-1]
    assert isinstance(tool_result, ToolMessage)
    assert json.loads(tool_result.content) == {"interviews": []}


@pytest.mark.asyncio
async def test_follow_up_keeps_history(client, monkeypatch):
    fake = use_fake_llm(monkeypatch, [
        tool_call("list_my_interviews"),
        AIMessage(content="You have no interviews yet."),
        AIMessage(content="Start one from the dashboard."),
    ])

    first = await client.post(
        "/coach/chat",
        json={"message": "How are my interviews going?"},
    )
    thread_id = first.json()["thread_id"]

    second = await client.post(
        "/coach/chat",
        json={"message": "What should I do?", "thread_id": thread_id},
    )

    assert second.status_code == 200
    assert second.json()["thread_id"] == thread_id

    # The follow-up call got the first turn too (after the system prompt).
    sent_texts = [message.text for message in fake.calls[2]]
    assert "How are my interviews going?" in sent_texts
    assert "You have no interviews yet." in sent_texts

    history = await client.get(f"/coach/chat/{thread_id}")

    assert history.status_code == 200
    # Tool calls and tool results are left out.
    assert history.json()["messages"] == [
        {"role": "user", "content": "How are my interviews going?"},
        {"role": "assistant", "content": "You have no interviews yet."},
        {"role": "user", "content": "What should I do?"},
        {"role": "assistant", "content": "Start one from the dashboard."},
    ]


@pytest.mark.asyncio
async def test_other_user_cannot_read_thread(client, monkeypatch):
    use_fake_llm(monkeypatch, [AIMessage(content="Hello!")])

    response = await client.post("/coach/chat", json={"message": "Hi"})
    thread_id = response.json()["thread_id"]

    other_users_view = await get_history(uuid4(), thread_id)

    assert other_users_view.messages == []


@pytest.mark.asyncio
async def test_chat_returns_503_when_llm_fails(client, monkeypatch):
    use_fake_llm(monkeypatch, [RuntimeError("provider down")])

    response = await client.post("/coach/chat", json={"message": "Hi"})

    assert response.status_code == 503


@pytest.mark.asyncio
async def test_chat_rejects_empty_message(client):
    response = await client.post("/coach/chat", json={"message": ""})

    assert response.status_code == 422


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", [get_interview_report, compare_attempts])
async def test_tools_return_errors_for_bad_or_unknown_ids(
    tool,
    test_user_id,
    test_session,
):
    # test_user_id comes first, so the schema (test_db) is set up before
    # test_session opens and dropped after it closes. In the other order
    # the session's open transaction blocks the DROP TABLEs forever.
    config = {"configurable": {"user_id": test_user_id, "db": test_session}}

    invalid = await tool.ainvoke({"interview_id": "not-a-uuid"}, config=config)
    unknown = await tool.ainvoke({"interview_id": str(uuid4())}, config=config)

    assert "error" in invalid
    assert "error" in unknown
