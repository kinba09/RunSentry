from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
import yaml
from conftest import ENVIRONMENT_ID, ORG_ID, PROJECT_ID
from google.protobuf.json_format import MessageToDict
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from runsentry_canonicalizer.redaction import Redactor
from runsentry_config import ContentCaptureMode, RedactionPolicy
from runsentry_schema import (
    AdapterContext,
    AdapterRegistry,
    GenericOtelAdapter,
    OpenInferenceAdapter,
    OperationType,
    RawEnvelope,
)


def test_golden_corpus_contains_required_scenarios() -> None:
    manifest = yaml.safe_load(Path("tests/golden-traces/manifest.yaml").read_text())
    required = {
        "basic_chat",
        "streaming_llm_call",
        "single_tool_call",
        "multiple_tool_calls",
        "parallel_tool_calls",
        "nested_tool_calls",
        "tool_failure",
        "model_failure",
        "timeout",
        "retrieval",
        "reranking",
        "memory_read",
        "memory_write",
        "multi_agent_handoff",
        "interrupted_session",
        "duplicate_event",
        "out_of_order_event",
        "missing_parent",
        "oversized_payload",
        "redacted_payload",
    }
    assert set(manifest["scenarios"]) == required
    assert {
        path.name.removesuffix(".otlp.pb") for path in Path("tests/golden-traces").glob("*.otlp.pb")
    } == required


def load_fixture(name: str) -> tuple[dict, tuple]:  # type: ignore[type-arg]
    body = Path(f"tests/golden-traces/{name}.otlp.pb").read_bytes()
    request = ExportTraceServiceRequest()
    request.ParseFromString(body)
    payload = MessageToDict(request)
    redacted = Redactor(RedactionPolicy(), ContentCaptureMode.SANITIZED).redact(payload)
    digest = hashlib.sha256(body).hexdigest()
    envelope = RawEnvelope(
        organization_id=ORG_ID,
        project_id=PROJECT_ID,
        environment_id=ENVIRONMENT_ID,
        source_format="otlp",
        source_schema_version="1.0.0",
        payload_sha256=digest,
        sanitized_payload_sha256=digest,
        payload=redacted.payload,
        idempotency_key=digest,
    )
    spans = AdapterRegistry([OpenInferenceAdapter(), GenericOtelAdapter()]).normalize(
        envelope,
        AdapterContext(
            organization_id=ORG_ID,
            project_id=PROJECT_ID,
            environment_id=ENVIRONMENT_ID,
        ),
    )
    return redacted.payload, tuple(spans)


@pytest.mark.parametrize(
    "name",
    yaml.safe_load(Path("tests/golden-traces/manifest.yaml").read_text())["scenarios"],
)
def test_golden_fixture_is_real_otlp_and_normalizes(name: str) -> None:
    _, spans = load_fixture(name)
    assert spans
    assert all(len(span.trace_id) == 32 and len(span.span_id) == 16 for span in spans)


def test_golden_edge_cases_preserve_reconstruction_semantics() -> None:
    _, duplicates = load_fixture("duplicate_event")
    assert len(duplicates) == 2
    assert duplicates[0].event_id == duplicates[1].event_id

    _, out_of_order = load_fixture("out_of_order_event")
    assert out_of_order[0].parent_span_id == out_of_order[1].span_id

    _, missing_parent = load_fixture("missing_parent")
    assert missing_parent[0].parent_span_id is not None
    assert missing_parent[0].parent_span_id != missing_parent[0].span_id


def test_golden_typed_details_and_redaction() -> None:
    _, streaming = load_fixture("streaming_llm_call")
    model = next(span for span in streaming if span.operation_type is OperationType.MODEL_GENERATE)
    assert model.streaming is not None
    assert model.streaming.time_to_first_token_ns == 10_000_000

    _, memory = load_fixture("memory_read")
    assert memory[0].memory is not None
    assert memory[0].memory.key == "customer-42"

    redacted, _ = load_fixture("redacted_payload")
    serialized = str(redacted)
    assert "person@example.com" not in serialized
    assert "very-secret" not in serialized
    assert "10.2.3.4" not in serialized
