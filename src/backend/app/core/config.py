from fastapi import Request
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    database_url: str = "postgresql+asyncpg://travel:travel@db:5432/travel"
    session_ttl_hours: int = Field(default=12, gt=0)
    log_level: str = "INFO"
    log_json: bool = True


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings
