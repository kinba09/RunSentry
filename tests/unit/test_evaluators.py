from __future__ import annotations

import json

import pytest
from conftest import make_span
from runsentry_eval import (
    EvalCase,
    EvalContext,
    MaximumLatencyEvaluator,
    NoRepeatedToolCallEvaluator,
    NoToolErrorEvaluator,
    Provenance,
    TaskCompletionJudge,
    ToolCalledEvaluator,
    builtin_registry,
)
from runsentry_provider import GenerationResponse, ProviderError
from runsentry_schema import OperationType, SpanStatus


def eval_case(trace) -> EvalCase:  # type: ignore[no-untyped-def]
    return EvalCase(
        id="case",
        input={"question": "add"},
        expected_behavior={"tool_name": "calculator", "maximum_latency_ms": 100},
        trace=trace,
        provenance=Provenance(source="test"),
    )


@pytest.mark.asyncio
async def test_deterministic_evaluators_return_evidence(trace_factory) -> None:  # type: ignore[no-untyped-def]
    trace = trace_factory(
        [
            make_span("root", duration_ms=50),
            make_span(
                "tool",
                operation=OperationType.TOOL_EXECUTE,
                parent_span_id="root",
                tool_name="calculator",
                tool_arguments={"left": 1, "right": 2},
                offset_ms=10,
            ),
        ]
    )
    case = eval_case(trace)
    results = [
        await ToolCalledEvaluator().evaluate(
            case, EvalContext(parameters={"tool_name": "calculator"})
        ),
        await NoToolErrorEvaluator().evaluate(case, EvalContext()),
        await MaximumLatencyEvaluator().evaluate(
            case, EvalContext(parameters={"maximum_latency_ms": 100})
        ),
        await NoRepeatedToolCallEvaluator().evaluate(case, EvalContext()),
    ]
    assert all(result.passed is True for result in results)
    assert results[0].evidence[0].reference == "tool"


@pytest.mark.asyncio
async def test_tool_error_and_repetition_fail(trace_factory) -> None:  # type: ignore[no-untyped-def]
    trace = trace_factory(
        [
            make_span(
                "one",
                operation=OperationType.TOOL_EXECUTE,
                tool_name="calculator",
                tool_arguments={"value": 1},
                tool_error=True,
                status=SpanStatus.ERROR,
            ),
            make_span(
                "two",
                operation=OperationType.TOOL_EXECUTE,
                tool_name="calculator",
                tool_arguments={"value": 1},
                offset_ms=20,
            ),
        ]
    )
    case = eval_case(trace)
    assert (await NoToolErrorEvaluator().evaluate(case, EvalContext())).passed is False
    repeated = await NoRepeatedToolCallEvaluator().evaluate(case, EvalContext())
    assert repeated.passed is False
    assert len(repeated.evidence) == 2


def test_registry_rejects_duplicates_and_supports_disable() -> None:
    registry = builtin_registry()
    with pytest.raises(ValueError, match="already registered"):
        registry.register(ToolCalledEvaluator())
    registry.disable("tool_called", "1.0.0")
    with pytest.raises(LookupError):
        registry.get("tool_called")


class FakeProvider:
    def __init__(self, output: dict) -> None:  # type: ignore[type-arg]
        self.output = output

    async def generate(self, request) -> GenerationResponse:  # type: ignore[no-untyped-def]
        return GenerationResponse(text=json.dumps(self.output), model=request.model)

    async def embed(self, texts: list[str], model: str) -> list[list[float]]:
        return [[0.0] for _ in texts]


class RetryingProvider(FakeProvider):
    def __init__(self, output: dict) -> None:  # type: ignore[type-arg]
        super().__init__(output)
        self.calls = 0

    async def generate(self, request) -> GenerationResponse:  # type: ignore[no-untyped-def]
        self.calls += 1
        if self.calls == 1:
            return GenerationResponse(text="not-json", model=request.model)
        return await super().generate(request)


class UnavailableProvider(FakeProvider):
    async def generate(self, request) -> GenerationResponse:  # type: ignore[no-untyped-def]
        del request
        raise ProviderError("provider timeout or rate limit with sensitive response")


@pytest.mark.asyncio
async def test_judge_requires_known_evidence_and_can_abstain(trace_factory) -> None:  # type: ignore[no-untyped-def]
    trace = trace_factory([make_span("root")])
    case = eval_case(trace)
    provider = FakeProvider(
        {
            "score": 1,
            "label": "pass",
            "confidence": 0.9,
            "explanation": "Completed.",
            "evidence_references": ["unknown"],
            "abstain": False,
        }
    )
    result = await TaskCompletionJudge().evaluate(
        case, EvalContext(provider=provider, evaluator_model="local")
    )
    assert result.label == "abstain"
    assert result.passed is None


@pytest.mark.asyncio
async def test_judge_accepts_schema_valid_evidence(trace_factory) -> None:  # type: ignore[no-untyped-def]
    trace = trace_factory([make_span("root")])
    provider = FakeProvider(
        {
            "score": 0.8,
            "label": "pass",
            "confidence": 0.85,
            "explanation": "The root output completes the task.",
            "evidence_references": ["root"],
            "abstain": False,
        }
    )
    result = await TaskCompletionJudge().evaluate(
        eval_case(trace), EvalContext(provider=provider, evaluator_model="local")
    )
    assert result.passed is True
    assert result.evidence[0].reference == "root"


@pytest.mark.asyncio
async def test_judge_retries_invalid_structured_output(trace_factory) -> None:  # type: ignore[no-untyped-def]
    trace = trace_factory([make_span("root")])
    provider = RetryingProvider(
        {
            "score": 1,
            "label": "pass",
            "confidence": 0.9,
            "explanation": "Completed.",
            "evidence_references": ["root"],
            "abstain": False,
        }
    )
    result = await TaskCompletionJudge().evaluate(
        eval_case(trace),
        EvalContext(provider=provider, evaluator_model="local", parse_retries=1),
    )
    assert result.passed is True
    assert provider.calls == 2


@pytest.mark.asyncio
async def test_judge_provider_failure_does_not_persist_provider_details(trace_factory) -> None:  # type: ignore[no-untyped-def]
    trace = trace_factory([make_span("root")])
    result = await TaskCompletionJudge().evaluate(
        eval_case(trace),
        EvalContext(provider=UnavailableProvider({}), evaluator_model="local"),
    )
    assert result.label == "error"
    assert result.error == "judge failed: ProviderError"
    assert "sensitive" not in result.model_dump_json()
