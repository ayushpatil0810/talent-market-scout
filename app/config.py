from typing import Literal

from pydantic import Field, SecretStr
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
