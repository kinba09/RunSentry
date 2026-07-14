import pytest
from pydantic import SecretStr, ValidationError
from runsentry_config import Settings


def test_production_rejects_insecure_defaults() -> None:
    with pytest.raises(ValidationError, match="secure cookies"):
        Settings(environment="production", cookie_secure=False)

    with pytest.raises(ValidationError, match="default object-storage"):
        Settings(
            environment="production",
            cookie_secure=True,
            s3_secret_key=SecretStr("runsentry-local-change-me"),
        )


def test_payload_limits_are_consistent() -> None:
    with pytest.raises(ValidationError, match="cannot exceed"):
        Settings(maximum_payload_bytes=65_536, large_content_threshold_bytes=65_537)


def test_unredacted_retention_requires_explicit_policy_version() -> None:
    with pytest.raises(ValidationError, match="versioned explicit privacy policy"):
        Settings(retain_unredacted_raw=True)

    configured = Settings(
        retain_unredacted_raw=True,
        privacy_policy_version="approved-unredacted-debug-2026-01",
    )
    assert configured.original_retention_days <= 30
