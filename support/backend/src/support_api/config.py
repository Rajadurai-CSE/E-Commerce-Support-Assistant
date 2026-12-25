"""Validated settings supplied through the support process environment."""

from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

Environment = Literal["development", "test", "production"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SUPPORT_", extra="ignore", hide_input_in_errors=True
    )

    environment: Environment = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_file: str | None = "logs/support.log"
    log_max_bytes: int = Field(default=5_000_000, ge=1024)
    log_backup_count: int = Field(default=3, ge=1, le=20)
    db_host: str = "127.0.0.1"
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_name: str | None = None
    db_user: str | None = None
    db_password: SecretStr | None = None
    db_sslmode: Literal["disable", "prefer", "require", "verify-ca", "verify-full"] = "prefer"
    db_connect_timeout: int = Field(default=5, ge=1, le=15)
    commerce_api_url: str = "http://127.0.0.1:8000"
    live_wait_seconds: int = Field(default=180, ge=1, le=1800)
    ticket_response_hours: int = Field(default=24, ge=1, le=168)
    general_chat_retention_hours: int = Field(default=24, ge=1, le=87600)
    general_chat_cleanup_batch_size: int = Field(default=100, ge=1, le=1000)

    @property
    def database_configured(self) -> bool:
        return bool(self.db_name and self.db_user and self.db_password)

    def database_url(self) -> URL:
        if not self.database_configured:
            raise ValueError("Support database settings are incomplete")
        assert self.db_password is not None
        return URL.create(
            "postgresql+psycopg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )
