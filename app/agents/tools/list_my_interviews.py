from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.agents.tools.context import get_user_and_db
from app.repositories.interview_repository import (
    get_user_interview_summaries,
)

# Enough of the job description for the LLM to tell interviews
# apart ("Senior Backend Engineer at ...") without spending tokens
# on the whole text. get_interview_report gives the longer excerpt.
JOB_TITLE_CHARS = 150


def _job_title(job_description: str) -> str:
    """The first non-empty line of the job description, cut short."""

    first_line = next(
        (line.strip() for line in job_description.splitlines() if line.strip()),
        "",
    )
    return first_line[:JOB_TITLE_CHARS]


@tool
async def list_my_interviews(config: RunnableConfig) -> dict:
    """List all of the user's interviews, newest first.

    Call this first whenever you need an interview_id, or when the user
    asks about their interviews, scores or progress in general. Returns
    {"interviews": [...]}, empty when the user has none yet. For each
    interview it returns: interview_id, job (start of the job
    description), created_at, latest_attempt (number), status
    (in_progress or completed), answered (e.g. "3/5"), latest_score
    and latest_recommendation (null until that attempt is completed),
    and best_score over all attempts."""

    user_id, db = get_user_and_db(config)
    rows = await get_user_interview_summaries(db, user_id)

    # A dict, not a bare list: ToolNode sends a list as content blocks,
    # and an empty list would reach the LLM as an empty result instead
    # of "no interviews". A dict is always sent as JSON text.
    interviews = [
        {
            "interview_id": str(row.interview_id),
            "job": _job_title(row.job_description),
            "created_at": row.created_at.date().isoformat(),
            "latest_attempt": row.attempt_number,
            "status": row.status.value,
            "answered": f"{row.answered_questions}/{row.total_questions}",
            "latest_score": row.overall_score,
            "latest_recommendation": (
                row.recommendation.value if row.recommendation else None
            ),
            "best_score": row.best_score,
        }
        for row in rows
    ]

    return {"interviews": interviews}
