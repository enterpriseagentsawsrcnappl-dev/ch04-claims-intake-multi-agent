"""Runtime settings, read from environment variables (12-factor)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CLAIMS_", extra="ignore")

    database_url: str | None = None          # None: in-memory store (tests, local demo)
    model_provider: str = "offline"          # "offline" or "bedrock"
    bedrock_model_id: str = "anthropic.claude-3-5-haiku-20241022-v1:0"
    aws_region: str = "us-east-1"
    textract_enabled: bool = False           # True: Amazon Textract reads document bytes (not used in tests)
    fraud_flag_score: int = 2                # signal weight at or above which a claim goes to fraud review


@lru_cache
def get_settings() -> Settings:
    return Settings()
