"""Generate deterministic OTLP/protobuf fixtures for normalization and recovery tests."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

BASE_NS = 1_767_225_600_000_000_000


@dataclass(frozen=True)
class SpanSpec:
    key: str
    name: str
    operation: str
    parent: str | None = None
    offset_ms: int = 0
    duration_ms: int = 20
    status: int = 1
    attributes: dict[str, Any] = field(default_factory=dict)
    id_key: str | None = None


def _trace_id(name: str) -> bytes:
    return hashlib.sha256(f"trace:{name}".encode()).digest()[:16]


def _span_id(scenario: str, key: str) -> bytes:
    return hashlib.sha256(f"span:{scenario}:{key}".encode()).digest()[:8]


def _attribute(container: Any, key: str, value: Any) -> None:
    item = container.add()
    item.key = key
    if isinstance(value, bool):
        item.value.bool_value = value
    elif isinstance(value, int):
        item.value.int_value = value
    elif isinstance(value, float):
        item.value.double_value = value
    else:
        item.value.string_value = (
            json.dumps(value, separators=(",", ":"))
            if isinstance(value, list | dict)
            else str(value)
        )


def _request(scenario: str, specs: list[SpanSpec]) -> ExportTraceServiceRequest:
    request = ExportTraceServiceRequest()
    resource = request.resource_spans.add()
    _attribute(resource.resource.attributes, "service.name", "golden-agent")
    _attribute(resource.resource.attributes, "service.version", "golden-1.0.0")
    scope = resource.scope_spans.add()
    scope.scope.name = "runsentry.golden"
    scope.scope.version = "1.0.0"
    ids = {spec.key: _span_id(scenario, spec.id_key or spec.key) for spec in specs}
    for spec in specs:
        span = scope.spans.add()
        span.trace_id = _trace_id(scenario)
        span.span_id = ids[spec.key]
        if spec.parent:
            span.parent_span_id = ids.get(spec.parent, _span_id(scenario, spec.parent))
        span.name = spec.name
        span.start_time_unix_nano = BASE_NS + spec.offset_ms * 1_000_000
        span.end_time_unix_nano = span.start_time_unix_nano + spec.duration_ms * 1_000_000
        span.status.code = spec.status
        _attribute(span.attributes, "runsentry.operation.type", spec.operation)
        _attribute(span.attributes, "runsentry.session.id", f"golden-{scenario}")
        for key, value in spec.attributes.items():
            _attribute(span.attributes, key, value)
    return request


def scenarios() -> dict[str, list[SpanSpec]]:
    model = {
        "gen_ai.operation.name": "chat",
        "gen_ai.system": "openai-compatible",
        "gen_ai.request.model": "golden-model",
        "gen_ai.usage.input_tokens": 12,
        "gen_ai.usage.output_tokens": 5,
    }
    tool = {
        "gen_ai.tool.name": "calculator",
        "gen_ai.tool.call.arguments": {"operation": "add", "left": 2, "right": 3},
        "gen_ai.tool.call.result": {"value": 5},
    }
    return {
        "basic_chat": [
            SpanSpec("root", "agent.run", "agent.invoke", attributes={"input.value": "hello"}),
            SpanSpec(
                "model",
                "model.chat",
                "model.generate",
                "root",
                2,
                10,
                attributes={**model, "output.value": "hello back"},
            ),
        ],
        "streaming_llm_call": [
            SpanSpec("root", "agent.run", "agent.invoke"),
            SpanSpec(
                "model",
                "model.stream",
                "model.generate",
                "root",
                1,
                50,
                attributes={
                    **model,
                    "gen_ai.request.is_streaming": True,
                    "gen_ai.response.first_token_time_unix_nano": BASE_NS + 11_000_000,
                },
            ),
        ],
        "single_tool_call": [
            SpanSpec("tool", "calculator.execute", "tool.execute", attributes=tool)
        ],
        "multiple_tool_calls": [
            SpanSpec("root", "agent.run", "agent.invoke", duration_ms=60),
            SpanSpec("one", "calculator.execute", "tool.execute", "root", 5, attributes=tool),
            SpanSpec(
                "two",
                "search.execute",
                "tool.execute",
                "root",
                30,
                attributes={
                    "gen_ai.tool.name": "search",
                    "gen_ai.tool.call.arguments": {"query": "weather"},
                    "gen_ai.tool.call.result": {"temperature": 72},
                },
            ),
        ],
        "parallel_tool_calls": [
            SpanSpec("root", "agent.run", "agent.invoke", duration_ms=50),
            SpanSpec("one", "calculator.execute", "tool.execute", "root", 5, 30, attributes=tool),
            SpanSpec(
                "two",
                "search.execute",
                "tool.execute",
                "root",
                5,
                25,
                attributes={
                    "gen_ai.tool.name": "search",
                    "gen_ai.tool.call.arguments": {"query": "parallel"},
                },
            ),
        ],
        "nested_tool_calls": [
            SpanSpec("root", "agent.run", "agent.invoke", duration_ms=70),
            SpanSpec(
                "outer",
                "browser.execute",
                "tool.execute",
                "root",
                5,
                50,
                attributes={"gen_ai.tool.name": "browser"},
            ),
            SpanSpec(
                "inner", "calculator.execute", "tool.execute", "outer", 10, 15, attributes=tool
            ),
        ],
        "tool_failure": [
            SpanSpec(
                "tool",
                "calculator.execute",
                "tool.execute",
                status=2,
                attributes={
                    **tool,
                    "tool.error": True,
                    "exception.type": "ValueError",
                    "exception.message": "division by zero",
                },
            )
        ],
        "model_failure": [
            SpanSpec(
                "model",
                "model.chat",
                "model.generate",
                status=2,
                attributes={
                    **model,
                    "exception.type": "ProviderError",
                    "exception.message": "upstream unavailable",
                },
            )
        ],
        "timeout": [
            SpanSpec(
                "model",
                "model.chat",
                "model.generate",
                duration_ms=30_000,
                status=2,
                attributes={
                    **model,
                    "exception.type": "TimeoutError",
                    "exception.message": "deadline exceeded",
                },
            )
        ],
        "retrieval": [
            SpanSpec(
                "retrieval",
                "knowledge.search",
                "retrieval.query",
                attributes={
                    "retrieval.query": "refund policy",
                    "retrieval.collection": "policies",
                    "retrieval.result.count": 3,
                    "output.value": [{"id": "doc-1", "score": 0.91}],
                },
            )
        ],
        "reranking": [
            SpanSpec(
                "rerank",
                "knowledge.rerank",
                "retrieval.rerank",
                attributes={"retrieval.query": "refund policy", "retrieval.result.count": 2},
            )
        ],
        "memory_read": [
            SpanSpec(
                "memory",
                "memory.read",
                "memory.read",
                attributes={"memory.type": "episodic", "memory.key": "customer-42"},
            )
        ],
        "memory_write": [
            SpanSpec(
                "memory",
                "memory.write",
                "memory.write",
                attributes={
                    "memory.type": "episodic",
                    "memory.key": "customer-42",
                    "output.value": {"stored": True},
                },
            )
        ],
        "multi_agent_handoff": [
            SpanSpec("source", "research-agent", "agent.invoke", duration_ms=50),
            SpanSpec(
                "handoff",
                "handoff-to-writer",
                "agent.handoff",
                "source",
                10,
                10,
                attributes={"agent.handoff.target": "writer-agent"},
            ),
            SpanSpec("target", "writer-agent", "agent.invoke", "handoff", 20, 20),
        ],
        "interrupted_session": [
            SpanSpec(
                "root",
                "agent.run",
                "agent.invoke",
                status=2,
                attributes={
                    "exception.type": "CancelledError",
                    "exception.message": "client disconnected",
                },
            )
        ],
        "duplicate_event": [
            SpanSpec("first", "duplicate", "custom", id_key="same"),
            SpanSpec("second", "duplicate", "custom", id_key="same"),
        ],
        "out_of_order_event": [
            SpanSpec(
                "child", "child-first-in-envelope", "tool.execute", "root", 20, attributes=tool
            ),
            SpanSpec("root", "root-later-in-envelope", "agent.invoke", duration_ms=60),
        ],
        "missing_parent": [
            SpanSpec("orphan", "orphan-tool", "tool.execute", "absent-parent", attributes=tool)
        ],
        "oversized_payload": [
            SpanSpec(
                "large",
                "large-output",
                "model.generate",
                attributes={**model, "output.value": "safe-large-value-" * 5000},
            )
        ],
        "redacted_payload": [
            SpanSpec(
                "sensitive",
                "sensitive-input",
                "agent.invoke",
                attributes={
                    "input.value": "Contact person@example.com with sk_test_1234567890abcdef and token at 10.2.3.4",
                    "http.request.header.authorization": "Bearer very-secret",
                },
            )
        ],
    }


def main() -> None:
    destination = Path(__file__).parents[1] / "tests" / "golden-traces"
    destination.mkdir(parents=True, exist_ok=True)
    for name, specs in scenarios().items():
        (destination / f"{name}.otlp.pb").write_bytes(
            _request(name, specs).SerializeToString(deterministic=True)
        )
    print(f"generated {len(scenarios())} fixtures in {destination}")


if __name__ == "__main__":
    main()
