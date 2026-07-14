from __future__ import annotations

import base64
import binascii
import hashlib
import json
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any, cast

from runsentry_schema.models import (
    AdapterContext,
    CanonicalSpan,
    CostMetadata,
    ErrorDetails,
    JsonPart,
    MemoryMetadata,
    ModelMetadata,
    OperationType,
    RawEnvelope,
    RetrievalMetadata,
    SpanStatus,
    StreamingMetadata,
    TextPart,
    TokenUsage,
    ToolMetadata,
    TraceAdapter,
)


def _json_value(value: Any) -> Any:
    if isinstance(value, dict):
        if "stringValue" in value:
            return value["stringValue"]
        if "boolValue" in value:
            return value["boolValue"]
        if "intValue" in value:
            try:
                return int(value["intValue"])
            except (TypeError, ValueError):
                return value["intValue"]
        if "doubleValue" in value:
            return value["doubleValue"]
        if "bytesValue" in value:
            return value["bytesValue"]
        if "arrayValue" in value:
            return [_json_value(item) for item in value["arrayValue"].get("values", [])]
        if "kvlistValue" in value:
            return _attributes(value["kvlistValue"].get("values", []))
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    return value


def _attributes(items: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    return {
        str(item["key"]): _json_value(item.get("value"))
        for item in items
        if isinstance(item, Mapping) and item.get("key")
    }


def _maybe_json(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    stripped = value.strip()
    if not stripped or stripped[0] not in '[{"':
        return value
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        return value


def _parts(value: Any) -> tuple[TextPart | JsonPart, ...]:
    if value is None:
        return ()
    value = _maybe_json(value)
    if isinstance(value, str):
        return (TextPart(text=value),)
    return (JsonPart(value=cast(Any, value)),)


def _time(ns: str | int | None) -> datetime:
    value = int(ns or 0)
    return datetime.fromtimestamp(value / 1_000_000_000, tz=UTC)


def _otel_id(value: Any, byte_length: int) -> str:
    text = str(value or "")
    if len(text) == byte_length * 2:
        try:
            bytes.fromhex(text)
            return text.lower()
        except ValueError:
            pass
    try:
        decoded = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return text.lower()
    return decoded.hex() if len(decoded) == byte_length else text.lower()


class AdapterRegistry:
    def __init__(self, adapters: Iterable[TraceAdapter] = ()) -> None:
        self._adapters: list[TraceAdapter] = list(adapters)

    def register(self, adapter: TraceAdapter) -> None:
        if any(
            item.name == adapter.name and item.version == adapter.version for item in self._adapters
        ):
            raise ValueError(f"adapter already registered: {adapter.name}@{adapter.version}")
        self._adapters.append(adapter)

    def select(self, envelope: RawEnvelope) -> TraceAdapter:
        ranked = sorted(
            ((adapter.can_handle(envelope), adapter) for adapter in self._adapters),
            key=lambda item: item[0],
            reverse=True,
        )
        if not ranked or ranked[0][0] <= 0:
            raise LookupError(f"no adapter can handle {envelope.source_format}")
        return ranked[0][1]

    def normalize(self, envelope: RawEnvelope, context: AdapterContext) -> list[CanonicalSpan]:
        return self.select(envelope).normalize(envelope, context)


class GenericOtelAdapter:
    name = "generic-otel"
    version = "1.0.0"

    def can_handle(self, envelope: RawEnvelope) -> float:
        if envelope.source_format == "otlp":
            return 0.5
        return 0.0

    def normalize(self, envelope: RawEnvelope, context: AdapterContext) -> list[CanonicalSpan]:
        if not envelope.payload:
            raise ValueError("OTLP envelope payload is unavailable")
        normalized: list[CanonicalSpan] = []
        resource_spans = cast(list[dict[str, Any]], envelope.payload.get("resourceSpans", []))
        for resource_group in resource_spans:
            resource_attributes = _attributes(
                cast(dict[str, Any], resource_group.get("resource", {})).get("attributes", [])
            )
            scope_groups = resource_group.get(
                "scopeSpans", resource_group.get("instrumentationLibrarySpans", [])
            )
            for scope_group in scope_groups:
                for span in scope_group.get("spans", []):
                    normalized.append(
                        self._normalize_span(
                            span,
                            resource_attributes=resource_attributes,
                            envelope=envelope,
                            context=context,
                        )
                    )
        return normalized

    def _normalize_span(
        self,
        span: Mapping[str, Any],
        *,
        resource_attributes: dict[str, Any],
        envelope: RawEnvelope,
        context: AdapterContext,
    ) -> CanonicalSpan:
        attributes = _attributes(cast(list[Mapping[str, Any]], span.get("attributes", [])))
        trace_id = _otel_id(span.get("traceId"), 16)
        span_id = _otel_id(span.get("spanId"), 8)
        raw_parent_id = span.get("parentSpanId")
        parent_span_id = _otel_id(raw_parent_id, 8) if raw_parent_id else None
        start = _time(cast(str | int | None, span.get("startTimeUnixNano")))
        end = _time(cast(str | int | None, span.get("endTimeUnixNano")))
        duration_ns = max(0, int((end - start).total_seconds() * 1_000_000_000))
        operation = self._operation(attributes)
        session_id = str(
            attributes.get("session.id")
            or attributes.get("gen_ai.conversation.id")
            or attributes.get("runsentry.session.id")
            or trace_id
        )
        status_data = cast(Mapping[str, Any], span.get("status", {}))
        status_code = str(status_data.get("code", "STATUS_CODE_UNSET"))
        status = {
            "STATUS_CODE_OK": SpanStatus.OK,
            "STATUS_CODE_ERROR": SpanStatus.ERROR,
            "1": SpanStatus.OK,
            "2": SpanStatus.ERROR,
        }.get(status_code, SpanStatus.UNSET)
        error = None
        if status is SpanStatus.ERROR or "exception.message" in attributes:
            error = ErrorDetails(
                type=self._string(attributes.get("exception.type")),
                message=self._string(
                    attributes.get("exception.message") or status_data.get("message")
                ),
                stacktrace=self._string(attributes.get("exception.stacktrace")),
            )
        model = self._model(attributes, resource_attributes)
        tool = self._tool(attributes, operation)
        retrieval = self._retrieval(attributes, operation)
        input_value = self._first(
            attributes,
            "gen_ai.input.messages",
            "input.value",
            "input",
        )
        output_value = self._first(
            attributes,
            "gen_ai.output.messages",
            "output.value",
            "output",
        )
        stable = f"{context.project_id}:{trace_id}:{span_id}:{start.isoformat()}"
        event_id = hashlib.sha256(stable.encode()).hexdigest()
        return CanonicalSpan(
            event_id=event_id,
            trace_id=trace_id,
            span_id=span_id,
            parent_span_id=parent_span_id,
            session_id=session_id,
            organization_id=context.organization_id,
            project_id=context.project_id,
            environment_id=context.environment_id,
            release_id=context.release_id,
            operation_type=operation,
            operation_name=str(span.get("name", "unnamed")),
            start_time=start,
            end_time=end,
            duration_ns=duration_ns,
            status=status,
            error=error,
            input=_parts(input_value),
            output=_parts(output_value),
            attributes=attributes,
            resource_attributes=resource_attributes,
            source_format=envelope.source_format,
            source_schema_version=envelope.source_schema_version,
            model=model,
            tool=tool,
            retrieval=retrieval,
            memory=self._memory(attributes, operation),
            token_usage=self._tokens(attributes),
            cost=self._cost(attributes),
            streaming=self._streaming(attributes, start),
            redaction=envelope.redaction,
            ingest_version=max(1, int(context.received_at.timestamp() * 1_000_000)),
        )

    @staticmethod
    def _first(attributes: Mapping[str, Any], *keys: str) -> Any:
        for key in keys:
            if key in attributes:
                return attributes[key]
        return None

    @staticmethod
    def _string(value: Any) -> str | None:
        return None if value is None else str(value)

    @staticmethod
    def _operation(attributes: Mapping[str, Any]) -> OperationType:
        explicit = attributes.get("runsentry.operation.type")
        if isinstance(explicit, str):
            try:
                return OperationType(explicit)
            except ValueError:
                return OperationType.CUSTOM
        openinference = str(attributes.get("openinference.span.kind", "")).upper()
        if openinference in {"LLM", "EMBEDDING"}:
            return (
                OperationType.MODEL_EMBED
                if openinference == "EMBEDDING"
                else OperationType.MODEL_GENERATE
            )
        if openinference == "TOOL":
            return OperationType.TOOL_EXECUTE
        if openinference in {"RETRIEVER", "RERANKER"}:
            return (
                OperationType.RETRIEVAL_RERANK
                if openinference == "RERANKER"
                else OperationType.RETRIEVAL_QUERY
            )
        if openinference == "AGENT":
            return OperationType.AGENT_INVOKE
        genai_operation = str(attributes.get("gen_ai.operation.name", "")).lower()
        if genai_operation in {"chat", "text_completion", "generate_content"}:
            return OperationType.MODEL_GENERATE
        if genai_operation in {"embeddings", "embed_content"}:
            return OperationType.MODEL_EMBED
        if "gen_ai.tool.name" in attributes or "tool.name" in attributes:
            return OperationType.TOOL_EXECUTE
        return OperationType.CUSTOM

    def _model(
        self, attributes: Mapping[str, Any], resource_attributes: Mapping[str, Any]
    ) -> ModelMetadata | None:
        model = self._first(
            attributes, "gen_ai.response.model", "gen_ai.request.model", "llm.model_name"
        )
        provider = self._first(attributes, "gen_ai.system", "gen_ai.provider.name", "llm.provider")
        if model is None and provider is None:
            return None
        return ModelMetadata(
            model=self._string(model),
            provider=self._string(provider or resource_attributes.get("service.name")),
            response_id=self._string(attributes.get("gen_ai.response.id")),
        )

    def _tool(self, attributes: Mapping[str, Any], operation: OperationType) -> ToolMetadata | None:
        if operation is not OperationType.TOOL_EXECUTE:
            return None
        return ToolMetadata(
            name=self._string(self._first(attributes, "gen_ai.tool.name", "tool.name")),
            call_id=self._string(self._first(attributes, "gen_ai.tool.call.id", "tool.call.id")),
            arguments=_maybe_json(
                self._first(attributes, "gen_ai.tool.call.arguments", "tool.arguments")
            ),
            result=_maybe_json(self._first(attributes, "gen_ai.tool.call.result", "tool.result")),
            is_error=bool(attributes.get("tool.error", False)),
        )

    def _retrieval(
        self, attributes: Mapping[str, Any], operation: OperationType
    ) -> RetrievalMetadata | None:
        if operation not in {OperationType.RETRIEVAL_QUERY, OperationType.RETRIEVAL_RERANK}:
            return None
        count = self._first(attributes, "retrieval.result.count", "retrieval.documents.count")
        return RetrievalMetadata(
            query=self._string(self._first(attributes, "retrieval.query", "input.value")),
            collection=self._string(attributes.get("retrieval.collection")),
            result_count=int(count) if count is not None else None,
        )

    def _memory(
        self, attributes: Mapping[str, Any], operation: OperationType
    ) -> MemoryMetadata | None:
        if operation not in {OperationType.MEMORY_READ, OperationType.MEMORY_WRITE}:
            return None
        return MemoryMetadata(
            memory_type=self._string(attributes.get("memory.type")),
            key=self._string(attributes.get("memory.key")),
        )

    @staticmethod
    def _tokens(attributes: Mapping[str, Any]) -> TokenUsage | None:
        input_tokens = attributes.get("gen_ai.usage.input_tokens")
        output_tokens = attributes.get("gen_ai.usage.output_tokens")
        if input_tokens is None and output_tokens is None:
            return None
        input_value = int(input_tokens or 0)
        output_value = int(output_tokens or 0)
        return TokenUsage(
            input_tokens=input_value,
            output_tokens=output_value,
            total_tokens=input_value + output_value,
        )

    @staticmethod
    def _cost(attributes: Mapping[str, Any]) -> CostMetadata | None:
        amount = attributes.get("gen_ai.usage.cost")
        if amount is None:
            return None
        return CostMetadata(
            amount=str(amount),
            currency=str(attributes.get("gen_ai.usage.cost_currency", "USD")),
            source="telemetry",
        )

    @staticmethod
    def _streaming(attributes: Mapping[str, Any], start: datetime) -> StreamingMetadata | None:
        first_ns = attributes.get("gen_ai.response.first_token_time_unix_nano")
        streaming = bool(attributes.get("gen_ai.request.is_streaming", False))
        if first_ns is None and not streaming:
            return None
        first = _time(first_ns) if first_ns is not None else None
        ttft = int((first - start).total_seconds() * 1_000_000_000) if first else None
        return StreamingMetadata(
            is_streaming=streaming,
            first_token_at=first,
            time_to_first_token_ns=max(ttft, 0) if ttft is not None else None,
        )


class OpenInferenceAdapter(GenericOtelAdapter):
    name = "openinference"
    version = "1.0.0"

    def can_handle(self, envelope: RawEnvelope) -> float:
        if envelope.source_format != "otlp" or not envelope.payload:
            return 0.0
        serialized = json.dumps(envelope.payload, separators=(",", ":"))
        return 0.9 if "openinference.span.kind" in serialized else 0.0
