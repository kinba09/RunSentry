from __future__ import annotations

import json
import time
from collections import Counter

from runsentry_schema import OperationType, SpanStatus

from runsentry_eval.models import EvalCase, EvalContext, EvalResult, Evidence


def _elapsed(started: float) -> int:
    return max(0, round((time.perf_counter() - started) * 1000))


def _error_result(name: str, version: str, started: float, message: str) -> EvalResult:
    return EvalResult(
        metric_name=name,
        metric_version=version,
        score=None,
        label="error",
        passed=None,
        confidence=None,
        explanation=None,
        latency_ms=_elapsed(started),
        error=message,
    )


class ToolCalledEvaluator:
    name = "tool_called"
    version = "1.0.0"
    required_fields = frozenset({"trace"})

    async def evaluate(self, case: EvalCase, context: EvalContext) -> EvalResult:
        started = time.perf_counter()
        if case.trace is None:
            return _error_result(self.name, self.version, started, "trace is required")
        tool_name = context.parameters.get("tool_name") or case.expected_behavior.get("tool_name")
        raw_minimum = context.parameters.get("minimum_count", 1)
        if not isinstance(raw_minimum, int):
            return _error_result(
                self.name, self.version, started, "minimum_count must be an integer"
            )
        minimum = raw_minimum
        if minimum < 1:
            return _error_result(self.name, self.version, started, "minimum_count must be positive")
        if not isinstance(tool_name, str) or not tool_name:
            return _error_result(self.name, self.version, started, "tool_name is required")
        matching = [
            span
            for span in case.trace.spans
            if span.operation_type is OperationType.TOOL_EXECUTE
            and span.tool is not None
            and span.tool.name == tool_name
        ]
        passed = len(matching) >= minimum
        return EvalResult(
            metric_name=self.name,
            metric_version=self.version,
            score=1.0 if passed else 0.0,
            label="pass" if passed else "fail",
            passed=passed,
            confidence=1.0,
            explanation=f"Observed {len(matching)} call(s) to {tool_name}; required at least {minimum}.",
            evidence=tuple(
                Evidence(kind="span", reference=span.span_id, description="Matching tool call")
                for span in matching
            ),
            latency_ms=_elapsed(started),
        )


class NoToolErrorEvaluator:
    name = "no_tool_error"
    version = "1.0.0"
    required_fields = frozenset({"trace"})

    async def evaluate(self, case: EvalCase, context: EvalContext) -> EvalResult:
        del context
        started = time.perf_counter()
        if case.trace is None:
            return _error_result(self.name, self.version, started, "trace is required")
        failures = [
            span
            for span in case.trace.spans
            if span.operation_type is OperationType.TOOL_EXECUTE
            and (
                span.status is SpanStatus.ERROR
                or span.error is not None
                or (span.tool is not None and span.tool.is_error)
            )
        ]
        passed = not failures
        return EvalResult(
            metric_name=self.name,
            metric_version=self.version,
            score=1.0 if passed else 0.0,
            label="pass" if passed else "fail",
            passed=passed,
            confidence=1.0,
            explanation="No tool failures were observed."
            if passed
            else f"Observed {len(failures)} tool failure(s).",
            evidence=tuple(
                Evidence(kind="span", reference=span.span_id, description="Tool failure")
                for span in failures
            ),
            latency_ms=_elapsed(started),
        )


class MaximumLatencyEvaluator:
    name = "maximum_latency"
    version = "1.0.0"
    required_fields = frozenset({"trace"})

    async def evaluate(self, case: EvalCase, context: EvalContext) -> EvalResult:
        started = time.perf_counter()
        if case.trace is None:
            return _error_result(self.name, self.version, started, "trace is required")
        configured = context.parameters.get("maximum_latency_ms") or case.expected_behavior.get(
            "maximum_latency_ms"
        )
        if not isinstance(configured, int | float) or configured <= 0:
            return _error_result(
                self.name, self.version, started, "positive maximum_latency_ms is required"
            )
        trace_start = min(span.start_time for span in case.trace.spans)
        trace_end = max(span.end_time for span in case.trace.spans)
        actual = (trace_end - trace_start).total_seconds() * 1000
        passed = actual <= float(configured)
        return EvalResult(
            metric_name=self.name,
            metric_version=self.version,
            score=1.0 if passed else 0.0,
            label="pass" if passed else "fail",
            passed=passed,
            confidence=1.0,
            explanation=f"Trace latency was {actual:.2f} ms; maximum is {float(configured):.2f} ms.",
            evidence=(
                Evidence(
                    kind="trace",
                    reference=case.trace.trace_id,
                    description="Measured end-to-end trace latency",
                    value=actual,
                ),
            ),
            latency_ms=_elapsed(started),
        )


class NoRepeatedToolCallEvaluator:
    name = "no_repeated_tool_call"
    version = "1.0.0"
    required_fields = frozenset({"trace"})

    async def evaluate(self, case: EvalCase, context: EvalContext) -> EvalResult:
        started = time.perf_counter()
        if case.trace is None:
            return _error_result(self.name, self.version, started, "trace is required")
        raw_maximum = context.parameters.get("maximum_identical_calls", 1)
        if not isinstance(raw_maximum, int):
            return _error_result(
                self.name, self.version, started, "maximum_identical_calls must be an integer"
            )
        maximum = raw_maximum
        if maximum < 1:
            return _error_result(
                self.name, self.version, started, "maximum_identical_calls must be positive"
            )
        scope = context.parameters.get("scope", "trace")
        if scope not in {"trace", "parent"}:
            return _error_result(self.name, self.version, started, "scope must be trace or parent")
        calls: list[tuple[str, str, str, str]] = []
        for span in case.trace.spans:
            if span.operation_type is not OperationType.TOOL_EXECUTE or span.tool is None:
                continue
            arguments = json.dumps(span.tool.arguments, sort_keys=True, separators=(",", ":"))
            parent = span.parent_span_id or "root" if scope == "parent" else "trace"
            calls.append((parent, span.tool.name or span.operation_name, arguments, span.span_id))
        counts = Counter((parent, name, arguments) for parent, name, arguments, _ in calls)
        repeated = {key: count for key, count in counts.items() if count > maximum}
        evidence = tuple(
            Evidence(
                kind="span",
                reference=span_id,
                description="Repeated identical tool call",
                value={"tool": name, "arguments": json.loads(arguments)},
            )
            for parent, name, arguments, span_id in calls
            if (parent, name, arguments) in repeated
        )
        passed = not repeated
        return EvalResult(
            metric_name=self.name,
            metric_version=self.version,
            score=1.0 if passed else 0.0,
            label="pass" if passed else "fail",
            passed=passed,
            confidence=1.0,
            explanation=(
                "No repeated identical tool calls were observed."
                if passed
                else f"Observed {len(repeated)} repeated tool-call signature(s)."
            ),
            evidence=evidence,
            latency_ms=_elapsed(started),
        )
