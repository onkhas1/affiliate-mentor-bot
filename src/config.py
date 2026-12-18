from dataclasses import dataclass
from pathlib import Path
import os
from dotenv import load_dotenv

DEFAULT_CHANNELS = [
    "cparip",
    "thepartnerkin",
    "protraffic_com",
    "trafficcardinal",
]


@dataclass(frozen=True)
class Settings:
    """Application settings loaded from environment variables."""

    telegram_bot_token: str
    llm_api_key: str
    llm_base_url: str
    llm_model: str
    timezone: str
    digest_hour: int
    digest_minute: int
    db_path: str = "data/digest.db"


def load_settings(env_path: str | Path | None = None) -> Settings:
    """Load settings from .env file and environment."""
    if env_path is not None:
        load_dotenv(dotenv_path=env_path, override=False)
    else:
        load_dotenv(override=False)

    return Settings(
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
        llm_api_key=os.getenv("LLM_API_KEY", "").strip(),
        llm_base_url=os.getenv("LLM_BASE_URL", "https://api.groq.com/openai/v1").strip().rstrip("/"),
        llm_model=os.getenv("LLM_MODEL", "openai/gpt-oss-120b").strip(),
        timezone=os.getenv("TIMEZONE", "Asia/Barnaul").strip(),
        digest_hour=int(os.getenv("DIGEST_HOUR", "10")),
        digest_minute=int(os.getenv("DIGEST_MINUTE", "0")),
        db_path=os.getenv("DB_PATH", "data/digest.db").strip(),
    )
