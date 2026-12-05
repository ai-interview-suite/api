from uuid import UUID

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.agents.tools.context import get_user_and_db
from app.repositories.interview_attempt_repository import (
    get_attempt_summaries,
)


@tool
async def compare_attempts(interview_id: str, config: RunnableConfig) -> dict:
    """Show how the user's score changed across all attempts of one
    interview, oldest first. Use it when the user asks whether they are
    improving or how a retake went. Take interview_id from
    list_my_interviews.

    For each attempt it returns attempt_number, status, answered (e.g.
    "5/5"), overall_score and recommendation (null until the attempt is
    completed) and completed_at. It also returns change: the latest
    completed score minus the first completed score. For the reasons
    behind a change (which sub-scores or questions moved), call
    get_interview_report for the attempts you want to compare."""

    user_id, db = get_user_and_db(config)

    try:
        parsed_id = UUID(interview_id)
    except ValueError:
        return {"error": "Invalid interview_id. Call list_my_interviews."}

    rows = await get_attempt_summaries(db, parsed_id, user_id)

    if not rows:
        return {"error": "No such interview for this user."}

    # The query returns newest first; a trend reads oldest first.
    attempts = [
        {
            "attempt_number": row.attempt_number,
            "status": row.status.value,
            "answered": f"{row.answered_questions}/{row.total_questions}",
            "overall_score": row.overall_score,
            "recommendation": (
                row.recommendation.value if row.recommendation else None
            ),
            "completed_at": (
                row.completed_at.date().isoformat() if row.completed_at else None
            ),
        }
        for row in reversed(rows)
    ]

    scores = [
        attempt["overall_score"]
        for attempt in attempts
        if attempt["overall_score"] is not None
    ]

    return {
        "interview_id": interview_id,
        "attempts": attempts,
        "change": scores[-1] - scores[0] if len(scores) >= 2 else None,
    }
