from uuid import UUID, uuid4

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.coach_graph import coach_graph
from app.schemas.coach import (
    CoachChatResponse,
    CoachHistoryResponse,
    CoachMessage,
    CoachRole,
)
from app.services.exceptions import (
    AIResponseValidationError,
    AIServiceUnavailableError,
)


def _checkpoint_thread_id(user_id: UUID, thread_id: UUID) -> str:
    """The key the checkpointer saves the thread under. The user's id
    comes first, so a thread_id sent by another user names a different,
    empty thread: nobody can read or continue someone else's chat."""

    return f"{user_id}:{thread_id}"


def _to_coach_message(message: BaseMessage) -> CoachMessage | None:
    """A saved message as the user sees it, or None for the agent's
    inner steps (tool calls and tool results)."""

    if isinstance(message, HumanMessage):
        return CoachMessage(role=CoachRole.USER, content=str(message.text))

    if isinstance(message, AIMessage) and not message.tool_calls:
        return CoachMessage(role=CoachRole.ASSISTANT, content=str(message.text))

    return None


async def chat(
    db: AsyncSession,
    user_id: UUID,
    message: str,
    thread_id: UUID | None,
) -> CoachChatResponse:
    """Send the user's message to the coach and return its reply.
    Starts a new thread when thread_id is None."""

    if thread_id is None:
        thread_id = uuid4()

    config: RunnableConfig = {
        "configurable": {
            # Read by the checkpointer: which conversation this is.
            "thread_id": _checkpoint_thread_id(user_id, thread_id),
            # Read by the tools (app/agents/tools/context.py).
            "user_id": user_id,
            "db": db,
        }
    }

    try:
        # Only the new message is sent: the checkpointer loads the
        # thread's earlier messages before the graph runs.
        result = await coach_graph.ainvoke(
            {"messages": [HumanMessage(content=message)]},
            config,
        )
    except Exception as e:
        raise AIServiceUnavailableError(
            "The coach is unavailable. Please try again."
        ) from e

    # The graph ends on the AI's final answer: the last message.
    reply = str(result["messages"][-1].text).strip()

    if not reply:
        raise AIResponseValidationError("The coach returned an empty reply.")

    return CoachChatResponse(thread_id=thread_id, reply=reply)


async def get_history(
    user_id: UUID,
    thread_id: UUID,
) -> CoachHistoryResponse:
    """The user's messages and the coach's replies in a thread, oldest
    first. Empty for an unknown thread, or one that belongs to another
    user."""

    config: RunnableConfig = {
        "configurable": {
            "thread_id": _checkpoint_thread_id(user_id, thread_id),
        }
    }

    snapshot = await coach_graph.aget_state(config)
    saved = snapshot.values.get("messages", [])

    messages = [
        coach_message
        for message in saved
        if (coach_message := _to_coach_message(message)) is not None
    ]

    return CoachHistoryResponse(thread_id=thread_id, messages=messages)
