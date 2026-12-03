from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_CATALOG = Path(__file__).parent / "fixtures" / "catalog.yaml"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MOCK_", extra="ignore")

    database_url: str = "postgresql+asyncpg://provider_mock:provider_mock@db:5432/provider_mock"
    # Comma-separated demo bearer tokens; each token is a separate caller.
    tokens: str = "travel-demo-token,other-demo-token"
    catalog_path: Path = DEFAULT_CATALOG
    quote_ttl_minutes: float = Field(default=15, gt=0)
    supplier_timeout_seconds: float = Field(default=1, ge=0)
    # Multiplies every fixture pending delay, so live sessions can resolve bookings faster.
    pending_scale: float = Field(default=1, ge=0)
    # Must exceed the application's provider read timeout to look like a lost response.
    lost_response_delay_seconds: float = Field(default=8, ge=0)
    retry_after_seconds: int = Field(default=5, ge=1)

    @property
    def token_set(self) -> frozenset[str]:
        return frozenset(token.strip() for token in self.tokens.split(",") if token.strip())
