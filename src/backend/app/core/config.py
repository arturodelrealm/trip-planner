from enum import StrEnum

from fastapi import Request
from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class TravelProviderKind(StrEnum):
    """Travel provider implementations; `app.provider` builds the one selected here."""

    HTTP = "http"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    database_url: str = "postgresql+asyncpg://travel:travel@db:5432/travel"
    session_ttl_hours: int = Field(default=12, gt=0)
    log_level: str = "INFO"
    log_json: bool = True

    travel_provider: TravelProviderKind = TravelProviderKind.HTTP
    provider_base_url: str = "http://provider-mock:4010/v1"
    provider_token: SecretStr = SecretStr("")
    provider_connect_timeout_seconds: float = Field(default=2, gt=0)
    provider_read_timeout_seconds: float = Field(default=5, gt=0)
    search_cache_ttl_seconds: int = Field(default=60, ge=0)


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings
