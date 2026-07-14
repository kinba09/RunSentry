from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from runsentry_schema import (
    CanonicalSpan,
    CanonicalTrace,
    OperationType,
    SpanStatus,
    ToolMetadata,
)

ORG_ID = UUID("00000000-0000-4000-8000-000000000001")
PROJECT_ID = UUID("00000000-0000-4000-8000-000000000002")
ENVIRONMENT_ID = UUID("00000000-0000-4000-8000-000000000003")


def make_span(
    span_id: str,
    *,
    operation: OperationType = OperationType.CUSTOM,
    parent_span_id: str | None = None,
    status: SpanStatus = SpanStatus.OK,
    duration_ms: int = 10,
    tool_name: str | None = None,
    tool_arguments: object = None,
    tool_error: bool = False,
    offset_ms: int = 0,
) -> CanonicalSpan:
    start = datetime(2026, 1, 1, tzinfo=UTC) + timedelta(milliseconds=offset_ms)
    end = start + timedelta(milliseconds=duration_ms)
    return CanonicalSpan(
        event_id=f"event-{span_id}",
        trace_id="a" * 32,
        span_id=span_id,
        parent_span_id=parent_span_id,
        session_id="session-1",
        organization_id=ORG_ID,
        project_id=PROJECT_ID,
        environment_id=ENVIRONMENT_ID,
        operation_type=operation,
        operation_name=tool_name or operation.value,
        start_time=start,
        end_time=end,
        duration_ns=duration_ms * 1_000_000,
        status=status,
        source_format="test",
        source_schema_version="1",
        tool=(
            ToolMetadata(
                name=tool_name,
                arguments=tool_arguments,
                result={"ok": not tool_error},
                is_error=tool_error,
            )
            if tool_name
            else None
        ),
    )


@pytest.fixture
def trace_factory():  # type: ignore[no-untyped-def]
    def factory(spans: list[CanonicalSpan]) -> CanonicalTrace:
        return CanonicalTrace(
            trace_id="a" * 32,
            session_id="session-1",
            organization_id=ORG_ID,
            project_id=PROJECT_ID,
            environment_id=ENVIRONMENT_ID,
            spans=tuple(spans),
        )

    return factory
