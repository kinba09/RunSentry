from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field
from runsentry_provider import ModelProvider
from runsentry_schema import CanonicalTrace
from runsentry_schema.models import JSONValue


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, arbitrary_types_allowed=True)


class Provenance(StrictModel):
    source: str
    source_id: str | None = None
    source_project_id: str | None = None
    source_environment_id: str | None = None
    source_session_ids: tuple[str, ...] = ()
    generator_version: str | None = None
    redaction_policy_version: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    reviewer: str | None = None
    review_status: str = "unreviewed"


class Evidence(StrictModel):
    kind: str
    reference: str
    description: str
    value: JSONValue = None


class EvalCase(StrictModel):
    id: str
    input: JSONValue
    expected_output: JSONValue = None
    expected_behavior: dict[str, JSONValue] = Field(default_factory=dict)
    reference_context: tuple[JSONValue, ...] = ()
    trace: CanonicalTrace | None = None
    metadata: dict[str, JSONValue] = Field(default_factory=dict)
    provenance: Provenance


class EvalResult(StrictModel):
    metric_name: str
    metric_version: str
    score: float | None
    label: str
    passed: bool | None
    confidence: float | None = Field(default=None, ge=0, le=1)
    explanation: str | None = None
    evidence: tuple[Evidence, ...] = ()
    evaluator_model: str | None = None
    evaluator_prompt_version: str | None = None
    latency_ms: int = Field(ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    estimated_cost: float | None = Field(default=None, ge=0)
    error: str | None = None


@dataclass(frozen=True, slots=True)
class EvalContext:
    parameters: dict[str, JSONValue] = field(default_factory=dict)
    configuration_version: str = "1"
    provider: ModelProvider | None = None
    evaluator_model: str | None = None
    timeout_seconds: float = 60
    parse_retries: int = 2

    def __post_init__(self) -> None:
        if not 1 <= self.timeout_seconds <= 600:
            raise ValueError("timeout_seconds must be between 1 and 600")
        if not 0 <= self.parse_retries <= 5:
            raise ValueError("parse_retries must be between 0 and 5")


class Evaluator(Protocol):
    name: str
    version: str
    required_fields: frozenset[str]

    async def evaluate(self, case: EvalCase, context: EvalContext) -> EvalResult: ...
