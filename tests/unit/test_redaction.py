import gzip

import pytest
from runsentry_canonicalizer.app import _decode_body
from runsentry_canonicalizer.redaction import Redactor
from runsentry_config import ContentCaptureMode, RedactionPolicy


def attribute(key: str, value: str) -> dict:  # type: ignore[type-arg]
    return {"key": key, "value": {"stringValue": value}}


def test_sensitive_values_and_denied_attributes_are_redacted() -> None:
    payload = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [
                        attribute(
                            "user.description", "Email me at person@example.com from 10.1.2.3"
                        ),
                        attribute("http.request.header.authorization", "Bearer secret-value"),
                        attribute("db.connection_string", "postgresql://user:pass@db/prod"),
                    ]
                }
            }
        ]
    }
    result = Redactor(RedactionPolicy(), ContentCaptureMode.SANITIZED).redact(payload)
    serialized = str(result.payload)
    assert "person@example.com" not in serialized
    assert "10.1.2.3" not in serialized
    assert "secret-value" not in serialized
    assert "user:pass" not in serialized
    assert {"email", "ip_address", "attribute_policy"}.issubset(result.detection_types)


def test_no_content_capture_removes_prompts_but_keeps_structure() -> None:
    payload = {
        "resourceSpans": [
            {
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "attributes": [
                                    attribute("gen_ai.input.messages", "private prompt"),
                                    attribute("gen_ai.request.model", "local-model"),
                                ]
                            }
                        ]
                    }
                ]
            }
        ]
    }
    result = Redactor(RedactionPolicy(), ContentCaptureMode.NONE).redact(payload)
    attributes = result.payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"]
    assert attributes[0]["value"]["stringValue"] == "[REDACTED:content_capture]"
    assert attributes[1]["value"]["stringValue"] == "local-model"


def test_gzip_otlp_body_is_decoded_with_a_hard_limit() -> None:
    body = b"protobuf-payload"
    assert _decode_body(gzip.compress(body), "gzip", 1024) == body
    with pytest.raises(Exception, match="payload is too large"):
        _decode_body(gzip.compress(body), "gzip", 4)


def test_otlp_nanosecond_fields_are_not_mistaken_for_payment_cards() -> None:
    payload = {
        "resourceSpans": [
            {
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "startTimeUnixNano": "1767225600000000000",
                                "endTimeUnixNano": "1767225600010000000",
                            }
                        ]
                    }
                ]
            }
        ]
    }
    outcome = Redactor(RedactionPolicy(), ContentCaptureMode.SANITIZED).redact(payload)
    span = outcome.payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
    assert span["startTimeUnixNano"] == "1767225600000000000"
    assert span["endTimeUnixNano"] == "1767225600010000000"


def test_otlp_temporal_integer_attributes_are_not_mistaken_for_payment_cards() -> None:
    payload = {
        "resourceSpans": [
            {
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "attributes": [
                                    {
                                        "key": "gen_ai.response.first_token_time_unix_nano",
                                        "value": {"intValue": "1767225600010000000"},
                                    }
                                ]
                            }
                        ]
                    }
                ]
            }
        ]
    }
    outcome = Redactor(RedactionPolicy(), ContentCaptureMode.SANITIZED).redact(payload)
    value = outcome.payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]["attributes"][0][
        "value"
    ]
    assert value == {"intValue": "1767225600010000000"}
