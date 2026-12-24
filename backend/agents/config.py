from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkerSettings(BaseSettings):
    """Worker settings. There is no database URL here, and there should never be one."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    api_url: str = "http://127.0.0.1:8000"
    worker_secret: str
    poll_seconds: float = 1.0
    llm_provider: Literal["none", "azure_openai"] = "none"
    llm_timeout_seconds: float = 12.0
    azure_openai_endpoint: str = ""
    azure_openai_api_key: str = ""
    azure_openai_deployment: str = ""
    azure_openai_api_version: str = ""
