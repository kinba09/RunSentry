from __future__ import annotations

from enum import StrEnum
from functools import lru_cache

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ContentCaptureMode(StrEnum):
    NONE = "none"
    SANITIZED = "sanitized"
    FULL = "full"


class RedactionPolicy(BaseSettings):
    model_config = SettingsConfigDict(extra="forbid", frozen=True)

    version: str = "1"
    replacement: str = "[REDACTED:{type}]"
    custom_patterns: tuple[str, ...] = ()
    attribute_allowlist: tuple[str, ...] = ()
    attribute_denylist: tuple[str, ...] = (
        "http.request.header.authorization",
        "http.request.header.cookie",
        "db.connection_string",
    )


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", ".env.local"),
        env_prefix="RUNSENTRY_",
        env_nested_delimiter="__",
        case_sensitive=False,
        extra="ignore",
    )

    environment: str = "development"
    log_level: str = "INFO"
    api_host: str = "0.0.0.0"  # noqa: S104 - container binding is intentional
    api_port: int = Field(default=8000, ge=1, le=65535)
    canonicalizer_port: int = Field(default=8001, ge=1, le=65535)
    database_url: str = "postgresql+asyncpg://runsentry:runsentry@postgres:5432/runsentry"
    clickhouse_url: str = "http://clickhouse:8123"
    clickhouse_database: str = Field(default="runsentry", pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")
    clickhouse_user: str = "runsentry"
    clickhouse_password: SecretStr = SecretStr("runsentry-local")
    s3_endpoint_url: str = "http://minio:9000"
    s3_access_key: SecretStr = SecretStr("runsentry")
    s3_secret_key: SecretStr = SecretStr("runsentry-local-change-me")
    s3_bucket_raw: str = "runsentry-raw"
    s3_bucket_content: str = "runsentry-content"
    s3_bucket_original: str = "runsentry-original"
    session_cookie_name: str = "runsentry_session"
    session_ttl_seconds: int = Field(default=28_800, ge=300, le=2_592_000)
    cookie_secure: bool = False
    allowed_origins: tuple[str, ...] = ("http://localhost:3000",)
    maximum_payload_bytes: int = Field(default=16_777_216, ge=65_536, le=268_435_456)
    large_content_threshold_bytes: int = Field(default=65_536, ge=1024)
    content_capture_mode: ContentCaptureMode = ContentCaptureMode.SANITIZED
    retain_unredacted_raw: bool = False
    privacy_policy_version: str = "default-deny-1"
    raw_retention_days: int = Field(default=30, ge=1, le=3650)
    original_retention_days: int = Field(default=1, ge=1, le=30)
    queue_max_attempts: int = Field(default=8, ge=1, le=100)
    queue_lease_seconds: int = Field(default=60, ge=5, le=3600)
    worker_poll_seconds: float = Field(default=0.5, ge=0.05, le=60)
    worker_metrics_port: int = Field(default=9101, ge=1, le=65535)
    bootstrap_enabled: bool = True
    judge_base_url: str = "http://ollama:11434/v1"
    judge_api_key: SecretStr | None = None
    judge_model: str | None = None
    judge_timeout_seconds: float = Field(default=60, ge=1, le=600)
    judge_parse_retries: int = Field(default=2, ge=0, le=5)
    redaction: RedactionPolicy = Field(default_factory=RedactionPolicy)

    @model_validator(mode="after")
    def validate_security(self) -> Settings:
        if self.environment.lower() == "production":
            if not self.cookie_secure:
                raise ValueError("secure cookies are required in production")
            if "change-me" in self.s3_secret_key.get_secret_value():
                raise ValueError("default object-storage credentials are forbidden in production")
        if self.retain_unredacted_raw and self.privacy_policy_version == "default-deny-1":
            raise ValueError(
                "unredacted raw retention requires a versioned explicit privacy policy"
            )
        if self.large_content_threshold_bytes > self.maximum_payload_bytes:
            raise ValueError("large content threshold cannot exceed the payload limit")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
