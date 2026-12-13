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
    llm_max_retries: int = 4

    # agent guardrails
    max_steps: int = 25
    max_run_tokens: int = 300_000
    tool_output_chars: int = 8_000
    context_soft_limit_chars: int = 120_000 

    # infra
    db_path: Path = Path("azazel.db")
    runs_dir: Path = Path("runs")
    redis_url: str = "redis://localhost:6379/0"
    sandbox_image: str = "azazel-sandbox:latest"
    sandbox_timeout_s: int = 120

    # GitHub App
    github_app_id: str = ""
    github_private_key_path: Path = Path("azazel.private-key.pem")
    github_webho


@lru_cache
def get_settings() -> Settings:
    return Settings()
