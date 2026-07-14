from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Literal, Protocol
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

type JSONScalar = str | int | float | bool | None
type JSONValue = JSONScalar | list[JSONValue] | dict[str, JSONValue]
Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, use_enum_values=False)


class OperationType(StrEnum):
    AGENT_INVOKE = "agent.invoke"
    WORKFLOW_INVOKE = "workflow.invoke"
    MODEL_GENERATE = "model.generate"
    MODEL_EMBED = "model.embed"
    TOOL_EXECUTE = "tool.execute"
    RETRIEVAL_QUERY = "retrieval.query"
    RETRIEVAL_RERANK = "retrieval.rerank"
    MEMORY_READ = "memory.read"
    MEMORY_WRITE = "memory.write"
    GUARDRAIL_CHECK = "guardrail.check"
    HUMAN_INPUT = "human.input"
    AGENT_HANDOFF = "agent.handoff"
    CUSTOM = "custom"


class SpanStatus(StrEnum):
    UNSET = "unset"
    OK = "ok"
    ERROR = "error"


class ObjectReference(StrictModel):
    bucket: Identifier
    key: str = Field(min_length=1, max_length=2048)
    content_type: str | None = Field(default=None, max_length=255)
    size_bytes: int = Field(ge=0)
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class TextPart(StrictModel):
    type: Literal["text"] = "text"
    text: str


class JsonPart(StrictModel):
    type: Literal["json"] = "json"
    value: JSONValue


class ImagePart(StrictModel):
    type: Literal["image_reference"] = "image_reference"
    reference: ObjectReference
    alt_text: str | None = None


class AudioPart(StrictModel):
    type: Literal["audio_reference"] = "audio_reference"
    reference: ObjectReference


class DocumentPart(StrictModel):
    type: Literal["document_reference"] = "document_reference"
    reference: ObjectReference
    title: str | None = None


class ToolCallPart(StrictModel):
    type: Literal["tool_call"] = "tool_call"
    call_id: str | None = None
    name: str
    arguments: JSONValue


class ToolResultPart(StrictModel):
    type: Literal["tool_result"] = "tool_result"
    call_id: str | None = None
    name: str | None = None
    result: JSONValue
    is_error: bool = False


class CitationPart(StrictModel):
    type: Literal["citation"] = "citation"
    uri: str
    title: str | None = None
    excerpt: str | None = None


class BinaryPart(StrictModel):
    type: Literal["unknown_binary"] = "unknown_binary"
    reference: ObjectReference


type ContentPart = Annotated[
    TextPart
    | JsonPart
    | ImagePart
    | AudioPart
    | DocumentPart
    | ToolCallPart
    | ToolResultPart
    | CitationPart
    | BinaryPart,
    Field(discriminator="type"),
]


class ModelMetadata(StrictModel):
    provider: str | None = None
    model: str | None = None
    response_id: str | None = None
    finish_reasons: tuple[str, ...] = ()
    parameters: Mapping[str, JSONValue] = Field(default_factory=dict)


class ToolMetadata(StrictModel):
    name: str | None = None
    call_id: str | None = None
    arguments: JSONValue = None
    result: JSONValue = None
    is_error: bool = False


class RetrievalMetadata(StrictModel):
    query: str | None = None
    collection: str | None = None
    result_count: int | None = Field(default=None, ge=0)
    document_ids: tuple[str, ...] = ()


class MemoryMetadata(StrictModel):
    memory_type: str | None = None
    key: str | None = None


class TokenUsage(StrictModel):
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)


class CostMetadata(StrictModel):
    amount: Decimal | None = Field(default=None, ge=Decimal(0))
    currency: Annotated[str, StringConstraints(to_upper=True, pattern=r"^[A-Z]{3}$")] = "USD"
    source: str | None = None


class StreamingMetadata(StrictModel):
    is_streaming: bool = False
    first_token_at: datetime | None = None
    time_to_first_token_ns: int | None = Field(default=None, ge=0)


class RedactionMetadata(StrictModel):
    policy_version: str
    original_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    detection_types: tuple[str, ...] = ()
    replacements: int = Field(default=0, ge=0)


class ErrorDetails(StrictModel):
    type: str | None = None
    message: str | None = None
    stacktrace: str | None = None
    attributes: Mapping[str, JSONValue] = Field(default_factory=dict)


class CanonicalSpan(StrictModel):
    event_id: Identifier
    trace_id: Identifier
    span_id: Identifier
    parent_span_id: Identifier | None = None
    session_id: Identifier
    organization_id: UUID
    project_id: UUID
    environment_id: UUID
    release_id: UUID | None = None
    operation_type: OperationType
    operation_name: str
    start_time: datetime
    end_time: datetime
    duration_ns: int = Field(ge=0)
    status: SpanStatus = SpanStatus.UNSET
    error: ErrorDetails | None = None
    input: tuple[ContentPart, ...] = ()
    output: tuple[ContentPart, ...] = ()
    attributes: Mapping[str, JSONValue] = Field(default_factory=dict)
    resource_attributes: Mapping[str, JSONValue] = Field(default_factory=dict)
    source_format: str
    source_schema_version: str
    canonical_schema_version: str = "1.0.0"
    model: ModelMetadata | None = None
    tool: ToolMetadata | None = None
    retrieval: RetrievalMetadata | None = None
    memory: MemoryMetadata | None = None
    token_usage: TokenUsage | None = None
    cost: CostMetadata | None = None
    streaming: StreamingMetadata | None = None
    redaction: RedactionMetadata | None = None
    content_hashes: tuple[str, ...] = ()
    object_references: tuple[ObjectReference, ...] = ()
    ingest_version: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def validate_times(self) -> CanonicalSpan:
        if self.start_time.tzinfo is None or self.end_time.tzinfo is None:
            raise ValueError("timestamps must be timezone-aware")
        if self.start_time.utcoffset() != UTC.utcoffset(
            self.start_time
        ) or self.end_time.utcoffset() != UTC.utcoffset(self.end_time):
            raise ValueError("timestamps must use UTC")
        if self.end_time < self.start_time:
            raise ValueError("end_time must not precede start_time")
        actual = int((self.end_time - self.start_time).total_seconds() * 1_000_000_000)
        if abs(actual - self.duration_ns) > 1_000:
            raise ValueError("duration_ns does not match timestamps")
        return self


class CanonicalTrace(StrictModel):
    trace_id: Identifier
    session_id: Identifier
    organization_id: UUID
    project_id: UUID
    environment_id: UUID
    release_id: UUID | None = None
    spans: tuple[CanonicalSpan, ...]

    @model_validator(mode="after")
    def validate_membership(self) -> CanonicalTrace:
        if not self.spans:
            raise ValueError("a canonical trace requires at least one span")
        for span in self.spans:
            if (
                span.trace_id != self.trace_id
                or span.organization_id != self.organization_id
                or span.project_id != self.project_id
                or span.environment_id != self.environment_id
            ):
                raise ValueError("span does not belong to trace")
        return self


class RawEnvelope(StrictModel):
    id: UUID = Field(default_factory=uuid4)
    organization_id: UUID
    project_id: UUID
    environment_id: UUID
    source_format: str
    source_schema_version: str
    received_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    payload_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    sanitized_payload_sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
    object_reference: ObjectReference | None = None
    payload: Mapping[str, JSONValue] | None = None
    redaction: RedactionMetadata | None = None
    idempotency_key: str


class AdapterContext(StrictModel):
    organization_id: UUID
    project_id: UUID
    environment_id: UUID
    release_id: UUID | None = None
    received_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class TraceAdapter(Protocol):
    name: str
    version: str

    def can_handle(self, envelope: RawEnvelope) -> float: ...

    def normalize(self, envelope: RawEnvelope, context: AdapterContext) -> list[CanonicalSpan]: ...
