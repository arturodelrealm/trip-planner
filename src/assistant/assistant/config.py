from enum import StrEnum

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class LLMProviderKind(StrEnum):
    """LLM implementations; `build_llm_client` builds the one selected here."""

    OPENAI_COMPATIBLE = "openai_compatible"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    log_level: str = "INFO"
    log_json: bool = True

    # Unset: the service starts and answers "not configured".
    llm_provider: LLMProviderKind | None = None
    llm_model: str = ""
    llm_base_url: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_timeout_seconds: float = Field(default=30, gt=0)
    # Retries on connection errors, 429 and 5xx, with the vendor's backoff.
    llm_max_retries: int = Field(default=2, ge=0)

    # The application's internal MCP endpoint; the trailing slash avoids a redirect.
    mcp_url: str = "http://api:8000/mcp/"
    mcp_timeout_seconds: float = Field(default=20, gt=0)

    assistant_max_tool_calls: int = Field(default=8, ge=1)
    assistant_timeout_seconds: float = Field(default=60, gt=0)

    @field_validator("llm_provider", mode="before")
    @classmethod
    def _empty_means_unset(cls, value: object) -> object:
        return None if value == "" else value
