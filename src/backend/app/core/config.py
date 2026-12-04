from enum import StrEnum
from pathlib import Path
from typing import Self

from fastapi import Request
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class TravelProviderKind(StrEnum):
    """Travel provider implementations; `app.provider` builds the one selected here."""

    HTTP = "http"


class DocumentFormat(StrEnum):
    """Trip document formats; `app.documents` builds the renderer selected here."""

    HTML = "html"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    database_url: str = "postgresql+asyncpg://travel:travel@db:5432/travel"
    session_ttl_hours: int = Field(default=12, gt=0)
    log_level: str = "INFO"
    log_json: bool = True
    worker_poll_interval_seconds: float = Field(default=1.0, gt=0)
    job_lease_seconds: int = Field(default=300, gt=0)
    job_handler_timeout_seconds: int = Field(default=240, gt=0)
    job_max_attempts: int = Field(default=5, gt=0)
    job_backoff_base_seconds: float = Field(default=2, gt=0)
    job_backoff_max_seconds: float = Field(default=300, gt=0)

    travel_provider: TravelProviderKind = TravelProviderKind.HTTP
    provider_base_url: str = "http://provider-mock:4010/v1"
    provider_token: SecretStr = SecretStr("")
    provider_connect_timeout_seconds: float = Field(default=2, gt=0)
    provider_read_timeout_seconds: float = Field(default=5, gt=0)
    search_cache_ttl_seconds: int = Field(default=60, ge=0)
    # Steps of one booking job chain (submit retries, or checks) before it stops and the
    # booking keeps its status with "Check again" offered.
    booking_max_checks: int = Field(default=8, ge=1)
    booking_poll_base_seconds: float = Field(default=5, gt=0)
    booking_poll_max_seconds: float = Field(default=300, gt=0)
    document_format: DocumentFormat = DocumentFormat.HTML
    # Shared by the API (downloads) and the worker (generation).
    document_storage_dir: Path = Path("/data/documents")

    @model_validator(mode="after")
    def _handler_timeout_within_lease(self) -> Self:
        # A handler still running when its lease expires would run twice at once.
        if self.job_handler_timeout_seconds >= self.job_lease_seconds:
            raise ValueError("job_handler_timeout_seconds must be shorter than job_lease_seconds")
        return self

    @model_validator(mode="after")
    def _booking_poll_cap_above_base(self) -> Self:
        if self.booking_poll_max_seconds < self.booking_poll_base_seconds:
            raise ValueError("booking_poll_max_seconds must not be below booking_poll_base_seconds")
        return self


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings
