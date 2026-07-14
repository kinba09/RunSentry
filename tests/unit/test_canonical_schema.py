from __future__ import annotations

import hashlib
from datetime import UTC, datetime

import pytest
from conftest import ENVIRONMENT_ID, ORG_ID, PROJECT_ID
from pydantic import ValidationError
from runsentry_schema import AdapterContext, GenericOtelAdapter, OperationType, RawEnvelope


def envelope(payload: dict) -> RawEnvelope:  # type: ignore[type-arg]
    digest = hashlib.sha256(b"test").hexdigest()
    return RawEnvelope(
        organization_id=ORG_ID,
        project_id=PROJECT_ID,
        environment_id=ENVIRONMENT_ID,
        source_format="otlp",
        source_schema_version="1.0.0",
        payload_sha256=digest,
        sanitized_payload_sha256=digest,
        payload=payload,
        idempotency_key=digest,
    )


def test_unknown_operation_and_attributes_are_preserved() -> None:
    payload = {
        "resourceSpans": [
            {
                "resource": {
                    "attributes": [{"key": "service.name", "value": {"stringValue": "custom"}}]
                },
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "traceId": "a" * 32,
                                "spanId": "b" * 16,
                                "name": "unknown.framework.action",
                                "startTimeUnixNano": "1767225600000000000",
                                "endTimeUnixNano": "1767225600010000000",
                                "attributes": [
                                    {"key": "vendor.future.field", "value": {"stringValue": "kept"}}
                                ],
                                "status": {"code": "STATUS_CODE_OK"},
                            }
                        ]
                    }
                ],
            }
        ]
    }
    span = GenericOtelAdapter().normalize(
        envelope(payload),
        AdapterContext(
            organization_id=ORG_ID, project_id=PROJECT_ID, environment_id=ENVIRONMENT_ID
        ),
    )[0]
    assert span.operation_type is OperationType.CUSTOM
    assert span.attributes["vendor.future.field"] == "kept"
    assert span.resource_attributes["service.name"] == "custom"


def test_session_falls_back_to_trace_id_and_missing_parent_is_safe() -> None:
    payload = {
        "resourceSpans": [
            {
                "resource": {},
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "traceId": "1" * 32,
                                "spanId": "2" * 16,
                                "parentSpanId": "3" * 16,
                                "name": "orphan",
                                "startTimeUnixNano": "1767225600000000000",
                                "endTimeUnixNano": "1767225600001000000",
                            }
                        ]
                    }
                ],
            }
        ]
    }
    span = GenericOtelAdapter().normalize(
        envelope(payload),
        AdapterContext(
            organization_id=ORG_ID, project_id=PROJECT_ID, environment_id=ENVIRONMENT_ID
        ),
    )[0]
    assert span.session_id == "1" * 32
    assert span.parent_span_id == "3" * 16


def test_canonical_span_rejects_naive_or_inconsistent_time() -> None:
    from conftest import make_span

    data = make_span("a").model_dump()
    data["start_time"] = datetime(2026, 1, 1)
    with pytest.raises(ValidationError, match="timezone-aware"):
        type(make_span("b")).model_validate(data)

    data = make_span("c").model_dump()
    data["duration_ns"] = 1
    with pytest.raises(ValidationError, match="does not match"):
        type(make_span("d")).model_validate(data)


def test_event_id_is_stable_for_duplicate_delivery() -> None:
    payload = {
        "resourceSpans": [
            {
                "resource": {},
                "scopeSpans": [
                    {
                        "spans": [
                            {
                                "traceId": "1" * 32,
                                "spanId": "2" * 16,
                                "name": "duplicate",
                                "startTimeUnixNano": "1767225600000000000",
                                "endTimeUnixNano": "1767225600001000000",
                            }
                        ]
                    }
                ],
            }
        ]
    }
    adapter = GenericOtelAdapter()
    context = AdapterContext(
        organization_id=ORG_ID,
        project_id=PROJECT_ID,
        environment_id=ENVIRONMENT_ID,
        received_at=datetime.now(UTC),
    )
    first = adapter.normalize(envelope(payload), context)[0]
    second = adapter.normalize(envelope(payload), context)[0]
    assert first.event_id == second.event_id
