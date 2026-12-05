from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user
from app.models.user import UserModel
from app.schemas.coach import (
    CoachChatRequest,
    CoachChatResponse,
    CoachHistoryResponse,
)
from app.services.coach_service import chat, get_history
from app.services.exceptions import (
    AIResponseValidationError,
    AIServiceUnavailableError,
)


router = APIRouter(
    prefix="/coach",
    tags=["coach"],
)


@router.post(
    "/chat",
    response_model=CoachChatResponse,
)
async def send_message(
    payload: CoachChatRequest,
    db: AsyncSession = Depends(get_db),
    current_user: UserModel = Depends(get_current_user),
):
    """Send a message to the coach. Leave thread_id out to start a new
    conversation; the response's thread_id continues it."""

    try:
        return await chat(
            db,
            current_user.user_id,
            payload.message,
            payload.thread_id,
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


@router.get(
    "/chat/{thread_id}",
    response_model=CoachHistoryResponse,
)
async def read_history(
    thread_id: UUID,
    current_user: UserModel = Depends(get_current_user),
):
    """The messages of one of the user's coach conversations, oldest
    first. Empty when there is no such conversation."""

    return await get_history(current_user.user_id, thread_id)
