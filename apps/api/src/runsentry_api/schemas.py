from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from runsentry_eval import EvalCase, EvalResult
from runsentry_schema import CanonicalTrace
from runsentry_schema.models import JSONValue


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class LoginRequest(ApiModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=12, max_length=1024)


class AuthResponse(ApiModel):
    user_id: UUID
    organization_id: UUID
    email: str
    role: str
    csrf_token: str


class ReleaseResponse(ApiModel):
    id: UUID
    version: str


class EnvironmentResponse(ApiModel):
    id: UUID
    slug: str
    name: str
    releases: list[ReleaseResponse] = Field(default_factory=list)


class ProjectResponse(ApiModel):
    id: UUID
    slug: str
    name: str
    environments: list[EnvironmentResponse]


class ProjectCreate(ApiModel):
    slug: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    name: str = Field(min_length=1, max_length=255)


class EnvironmentCreate(ApiModel):
    slug: str = Field(min_length=1, max_length=100, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    name: str = Field(min_length=1, max_length=255)


class TraceSummary(ApiModel):
    trace_id: str
    session_id: str
    start_time: datetime
    end_time: datetime
    duration_ns: int
    span_count: int
    error_count: int
    input_tokens: int
    output_tokens: int
    model: str | None = None
    tool: str | None = None


class TracePage(ApiModel):
    items: list[TraceSummary]
    total: int
    limit: int
    offset: int


class TraceDetail(ApiModel):
    trace: CanonicalTrace
    root_span_ids: list[str]
    orphan_span_ids: list[str]
    eval_results: list[EvalResult]


class SessionDetail(ApiModel):
    session_id: str
    traces: list[CanonicalTrace]


class OverviewResponse(ApiModel):
    sessions: int
    traces: int
    failed_traces: int
    tool_errors: int
    model_errors: int
    input_tokens: int
    output_tokens: int
    cost: str
    p50_latency_ns: int
    p95_latency_ns: int
    p99_latency_ns: int
    p50_ttft_ns: int
    p95_ttft_ns: int


class EvaluatorConfig(ApiModel):
    name: str
    version: str | None = None
    parameters: dict[str, JSONValue] = Field(default_factory=dict)
    configuration_version: str = "1"
    required: bool = True


class EvalRunRequest(ApiModel):
    trace_id: str
    case: EvalCase
    evaluators: list[EvaluatorConfig] = Field(min_length=1)


class EvalRunResponse(ApiModel):
    id: UUID
    project_id: UUID
    trace_id: str
    status: str
    error: str | None = None
    created_at: datetime
    updated_at: datetime
    results: list[EvalResult] = Field(default_factory=list)


class EvalRunPage(ApiModel):
    items: list[EvalRunResponse]
    total: int
    limit: int
    offset: int


class DatasetCreate(ApiModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=4000)
    version: str = Field(min_length=1, max_length=100)
    cases: list[EvalCase] = Field(default_factory=list)


class DatasetResponse(ApiModel):
    id: UUID
    name: str
    description: str | None
    created_at: datetime
    updated_at: datetime
    versions: list[str] = Field(default_factory=list)
    case_count: int = 0


class ErrorResponse(ApiModel):
    detail: str
    correlation_id: str


def clean_numeric_overview(raw: dict[str, Any]) -> OverviewResponse:
    integer_keys = {
        "sessions",
        "traces",
        "failed_traces",
        "tool_errors",
        "model_errors",
        "input_tokens",
        "output_tokens",
        "p50_latency_ns",
        "p95_latency_ns",
        "p99_latency_ns",
        "p50_ttft_ns",
        "p95_ttft_ns",
    }
    values: dict[str, Any] = {key: int(raw.get(key) or 0) for key in integer_keys}
    values["cost"] = str(raw.get("cost") or "0")
    return OverviewResponse.model_validate(values)
