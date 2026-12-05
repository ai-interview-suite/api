from app.agents.tools.compare_attempts import compare_attempts
from app.agents.tools.get_interview_report import get_interview_report
from app.agents.tools.list_my_interviews import list_my_interviews

# The tools the coach agent may call. The graph binds this list to the
# LLM (so it knows the tools exist) and gives it to the ToolNode (so
# their calls run). Adding a tool here is enough to give it to the coach.
COACH_TOOLS = [
    list_my_interviews,
    get_interview_report,
    compare_attempts,
]

__all__ = [
    "COACH_TOOLS",
    "compare_attempts",
    "get_interview_report",
    "list_my_interviews",
]
