"""Validated settings supplied through the e-commerce process environment."""

from pathlib import Path
from typing import Literal, Self

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

Environment = Literal["development", "test", "production"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ECOMMERCE_", extra="ignore", hide_input_in_errors=True
    )

    environment: Environment = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_file: str | None = "logs/ecommerce.log"
    log_max_bytes: int = Field(default=5_000_000, ge=1024)
    log_backup_count: int = Field(default=3, ge=1, le=20)
    llm_log_responses: bool | None = None
    llm_log_response_max_chars: int = Field(default=8000, ge=100, le=64000)
    db_host: str = "127.0.0.1"
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_name: str | None = None
    db_user: str | None = None
    db_password: SecretStr | None = None
    app_db_user: str | None = None
    app_db_password: SecretStr | None = None
    db_sslmode: Literal["disable", "prefer", "require", "verify-ca", "verify-full"] = "prefer"
    db_connect_timeout: int = Field(default=5, ge=1, le=15)
    support_api_url: str = "http://127.0.0.1:8001"
    support_timeout_seconds: int = Field(default=10, ge=1, le=60)
    general_chat_cleanup_interval_seconds: int = Field(default=3600, ge=1, le=86400)
    google_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("GOOGLE_API_KEY", "ECOMMERCE_GOOGLE_API_KEY")
    )
    local_router_enabled: bool = True
    turn_timeout_seconds: int = Field(default=75, ge=5, le=300)
    agent_max_rounds: int = Field(default=3, ge=1, le=6)
    agent_max_tool_calls: int = Field(default=6, ge=1, le=12)
    llm_model: str = "gemini-3.5-flash-lite"
    security_model: str = Field(default="gemini-3.5-flash-lite", min_length=1)
    security_timeout_seconds: int = Field(default=12, ge=1, le=60)
    llm_timeout_seconds: int = Field(default=45, ge=5, le=120)
    memory_history_tokens: int = Field(default=2400, ge=128, le=32000)
    memory_summary_tokens: int = Field(default=500, ge=64, le=2000)
    memory_summary_input_tokens: int = Field(default=6000, ge=2048, le=32000)
    llm_input_token_budget: int = Field(default=24000, ge=2048, le=128000)
    # Opt in only for local debugging: summaries and item names can contain customer data.
    memory_log_contents: bool = False
    # Optional local screening is scoped to untrusted text returned by tools.
    tool_output_guard_enabled: bool = False
    prompt_guard_model: str = "meta-llama/Llama-Prompt-Guard-2-22M"
    prompt_guard_revision: str = "11614a155199674a0a95e6602d6ab0417b790ed0"
    prompt_guard_cache_dir: str = ".cache/huggingface"
    prompt_guard_threshold: float = Field(default=0.5, gt=0, lt=1)
    retrieval_mode: Literal["hybrid", "fts"] = "hybrid"
    # Model topic labels are hints by default, not hard retrieval boundaries.
    retrieval_filter_topic: bool = False
    retrieval_embedding_model: str = "sentence-transformers/multi-qa-MiniLM-L6-cos-v1"
    retrieval_embedding_revision: str = "b207367332321f8e44f96e224ef15bc607f4dbf0"
    retrieval_reranker_model: str = "cross-encoder/ms-marco-MiniLM-L6-v2"
    retrieval_reranker_revision: str = "233902d25c440f23af6f7d6e94d2946bac0bee0a"
    retrieval_cache_dir: str = ".cache/huggingface"
    retrieval_candidates: int = Field(default=8, ge=1, le=30)
    retrieval_rerank_candidates: int = Field(default=10, ge=1, le=30)
    # Raw cross-encoder logit, not a calibrated probability or a security score.
    # Current-policy smoke checks include relevant negative logits (see docs/retrieval.md).
    retrieval_min_score: float = Field(default=-3.5, allow_inf_nan=False)

    @field_validator("retrieval_cache_dir")
    @classmethod
    def resolve_retrieval_cache(cls, value: str) -> str:
        """Resolve the shared cache consistently for the CLI, debugger and API."""
        path = Path(value).expanduser()
        if path.is_absolute():
            return str(path)
        root = Path(__file__).resolve().parents[4]
        if not (root / "ecommerce" / "backend" / "pyproject.toml").is_file():
            root = Path.cwd()
        return str((root / path).resolve())

    @property
    def log_model_responses(self) -> bool:
        if self.llm_log_responses is not None:
            return self.llm_log_responses
        return self.environment == "development"

    @model_validator(mode="after")
    def validate_runtime_credentials(self) -> Self:
        if bool(self.app_db_user) != bool(self.app_db_password):
            raise ValueError("APP_DB_USER and APP_DB_PASSWORD must be configured together")
        return self

    @property
    def database_configured(self) -> bool:
        return bool(self.db_name and self.db_user and self.db_password)

    def database_url(self, *, migration: bool = False) -> URL:
        """Build from components so punctuation in passwords requires no URL encoding."""
        if not self.database_configured:
            raise ValueError("Local database settings are incomplete")
        user = self.db_user if migration else (self.app_db_user or self.db_user)
        password = self.db_password if migration else (self.app_db_password or self.db_password)
        assert password is not None
        return URL.create(
            "postgresql+psycopg",
            username=user,
            password=password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )
