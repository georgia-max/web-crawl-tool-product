from typing import Annotated

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

Secret = Annotated[SecretStr, Field(min_length=1)]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True,  # errors would otherwise show the other keys
    )

    serper_api_key: Secret
    exa_api_key: Secret
    openrouter_api_key: Secret
    database_url: Secret

    model: str = "anthropic/claude-haiku-5.5"
    prompt_version: str = "2"
    max_new_pages: int = 100
    window_days: int = 90
    read_concurrency: int = 10
    search_timeout_s: float = 900

    @property
    def extractor(self) -> str:
        """Stored with every page read, so pages can be read again after a change."""
        return f"{self.model}/{self.prompt_version}"
