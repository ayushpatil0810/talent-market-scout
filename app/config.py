from typing import Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import Runnable
from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

Provider = Literal["gemini", "openai", "anthropic"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore", env_ignore_empty=True)

    llm_provider: Provider = "gemini"
    primary_model: str = "gemini-2.5-flash"
    reasoning_model: str = "gemini-2.5-pro"
    fallback_provider: Provider | None = None
    fallback_model: str | None = None
    google_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    adzuna_app_id: str = ""
    adzuna_app_key: SecretStr = SecretStr("")

    min_postings_threshold: int = Field(default=15, ge=1)
    max_search_retries: int = Field(default=2, ge=0, le=2)
    batch_size: int = Field(default=40, ge=1, le=40)
    sqlite_db_path: str = "data/checkpoints.sqlite"


def _provider_model(settings: Settings, provider: Provider, model: str) -> BaseChatModel:
    keys = {"gemini": settings.google_api_key, "openai": settings.openai_api_key,
            "anthropic": settings.anthropic_api_key}
    key = keys[provider]
    if not key or not key.get_secret_value():
        raise ValueError(f"No API key configured for {provider}.")
    options = {"model": model, "api_key": key.get_secret_value(), "timeout": 60, "max_retries": 0}
    if provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(**options)
    if provider == "openai":
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(**options)
    from langchain_anthropic import ChatAnthropic

    return ChatAnthropic(**options)


def build_fallback_model(settings: Settings) -> BaseChatModel | None:
    if settings.fallback_provider and settings.fallback_model:
        return _provider_model(settings, settings.fallback_provider, settings.fallback_model)
    return None


def build_chat_model(reasoning: bool = False, *, settings: Settings | None = None) -> BaseChatModel:
    settings = settings or Settings()
    model = settings.reasoning_model if reasoning else settings.primary_model
    return _provider_model(settings, settings.llm_provider, model)


def get_structured_chain(schema: type[BaseModel], use_reasoning: bool = False) -> Runnable:
    settings = Settings()
    try:
        fallback = build_fallback_model(settings)
    except ValueError:
        fallback = None
    try:
        primary = build_chat_model(reasoning=use_reasoning, settings=settings)
    except ValueError:
        if fallback is None:
            raise
        return fallback.with_structured_output(schema).with_retry(stop_after_attempt=2)
    chain = primary.with_structured_output(schema).with_retry(stop_after_attempt=2)
    if fallback is not None:
        chain = chain.with_fallbacks([fallback.with_structured_output(schema).with_retry(stop_after_attempt=2)])
    return chain
