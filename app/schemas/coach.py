from enum import Enum
from uuid import UUID

from pydantic import BaseModel, Field


class CoachChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    # Leave it out to start a new conversation; send the thread_id of
    # a previous response to continue that one.
    thread_id: UUID | None = None


class CoachChatResponse(BaseModel):
    thread_id: UUID
    reply: str


class CoachRole(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"


class CoachMessage(BaseModel):
    role: CoachRole
    content: str


class CoachHistoryResponse(BaseModel):
    thread_id: UUID
    # Oldest first. Only what the user typed and the coach's replies:
    # tool calls and tool results are left out.
    messages: list[CoachMessage]
