from uuid import UUID

from langchain_core.runnables import RunnableConfig
from sqlalchemy.ext.asyncio import AsyncSession


def get_user_and_db(config: RunnableConfig) -> tuple[UUID, AsyncSession]:
    """The signed-in user's id and the request's DB session, which the
    coach service puts in config["configurable"] when it runs the graph.

    Tools take them from here, never from their own arguments: the LLM
    chooses tool arguments, so a user_id argument would let it read
    another user's interviews. LangGraph passes the config to every
    tool that declares a `config: RunnableConfig` parameter, and hides
    that parameter from the LLM."""

    configurable = config.get("configurable", {})
    user_id = configurable.get("user_id")
    db = configurable.get("db")

    if user_id is None or db is None:
        raise RuntimeError(
            "Coach tools need user_id and db in config['configurable']"
        )

    return user_id, db
