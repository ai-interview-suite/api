from langchain_openai import ChatOpenAI

from app.config import settings


def get_llm() -> ChatOpenAI:
    # OpenRouter speaks the OpenAI API, so LangChain's OpenAI
    # wrapper works by pointing base_url at OpenRouter.
    return ChatOpenAI(
        model=settings.ai_model,
        base_url=settings.openrouter_base_url,
        api_key=settings.openrouter_api_key,
        timeout=30,
    )
