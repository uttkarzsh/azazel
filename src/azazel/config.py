from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AZAZEL_", env_file=".env", extra="ignore")

    # LLM: any OpenAI-compatible endpoint that supports tool calling
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = "set-me"
    llm_timeout_s: float = 120.0

    # agent guardrails
    max_steps: int = 20
    max_run_tokens: int = 200_000
    tool_output_chars: int = 8_000

    # infra
    db_path: Path = Path("azazel.db")
    runs_dir: Path = Path("runs")

    # GitHub App
    github_app_id: str = ""
    github_private_key_path: Path = Path("azazel.private-key.pem")
    github_webhook_secret: SecretStr = SecretStr("")


@lru_cache
def get_settings() -> Settings:
    return Settings()
