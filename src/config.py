from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    anthropic_api_key: str = ""
    telegram_bot_token: str = ""
    allowed_telegram_user_id: int = 0

    scan_cron_hour: int = Field(9, ge=0, le=23)
    scan_cron_minute: int = Field(0, ge=0, le=59)
    timezone: str = "Europe/Berlin"

    db_path: Path = Path("data/jobs.db")
    resume_path: Path = Path("data/resume.md")

    haiku_model: str = "claude-haiku-5-5"
    sonnet_model: str = "claude-sonnet-5-5"
    max_evaluations_per_scan: int = 40
    linkedin_max_pages: int = 2
    linkedin_max_jobs: int = 40
    linkedin_min_delay: float = Field(3.5, ge=0)  # seconds between LinkedIn requests
    linkedin_max_delay: float = Field(6.5, ge=0)
    max_description_chars: int = 6000


@lru_cache
def get_settings() -> Settings:
    return Settings()
