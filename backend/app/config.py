from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """API settings. Secrets have no defaults, so a missing one stops startup."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str  # restricted role, used by the API
    owner_database_url: str = ""  # owner role, used only by migrations and the CLI
    session_secret: str
    agent_token_secret: str
    worker_secret: str
    session_hours: int = 8
    cookie_secure: bool = True
    agent_lease_seconds: int = 60
    agent_max_attempts: int = 3


@lru_cache
def settings() -> Settings:
    s = Settings()
    for name in ("session_secret", "agent_token_secret", "worker_secret"):
        if len(getattr(s, name)) < 32:
            raise RuntimeError(f"{name.upper()} must be at least 32 characters")
    return s
