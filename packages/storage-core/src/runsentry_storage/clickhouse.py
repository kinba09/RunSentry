from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from typing import Any, ClassVar
from uuid import NAMESPACE_URL, UUID, uuid5

import clickhouse_connect
from runsentry_eval.models import EvalResult
from runsentry_schema import CanonicalSpan


class ClickHouseSpanRepository:
    SPAN_COLUMNS: ClassVar[list[str]] = [
        "organization_id",
        "project_id",
        "environment_id",
        "release_id",
        "event_id",
        "trace_id",
        "span_id",
        "parent_span_id",
        "session_id",
        "operation_type",
        "operation_name",
        "start_time",
        "end_time",
        "duration_ns",
        "status",
        "model_provider",
        "model_name",
        "tool_name",
        "input_tokens",
        "output_tokens",
        "cost_amount",
        "cost_currency",
        "ttft_ns",
        "span_json",
        "ingest_version",
    ]

    def __init__(self, *, url: str, database: str, username: str, password: str) -> None:
        self._url = url
        self._database = database
        self._username = username
        self._password = password
        self._client: Any = None

    async def _get_client(self) -> Any:
        if self._client is None:
            self._client = await clickhouse_connect.get_async_client(
                dsn=self._url,
                database=self._database,
                username=self._username,
                password=self._password,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None

    async def ping(self) -> bool:
        client = await self._get_client()
        result = await client.query("SELECT 1")
        return bool(result.result_rows and result.result_rows[0][0] == 1)

    async def insert_spans(self, spans: list[CanonicalSpan]) -> None:
        if not spans:
            return
        client = await self._get_client()
        rows = [self._span_row(span) for span in spans]
        await client.insert("canonical_spans", rows, column_names=self.SPAN_COLUMNS)
        grouped: dict[tuple[UUID, UUID, UUID, str], list[CanonicalSpan]] = defaultdict(list)
        for span in spans:
            grouped[
                (span.organization_id, span.project_id, span.environment_id, span.trace_id)
            ].append(span)
        now_version = int(datetime.now(UTC).timestamp() * 1_000_000)
        trace_rows = []
        sessions: set[tuple[UUID, UUID, UUID, str]] = set()
        for (organization_id, project_id, environment_id, trace_id), _ in grouped.items():
            items = await self.get_trace(project_id, trace_id)
            start = min(item.start_time for item in items)
            end = max(item.end_time for item in items)
            sessions.add((organization_id, project_id, environment_id, items[0].session_id))
            trace_rows.append(
                [
                    str(organization_id),
                    str(project_id),
                    str(environment_id),
                    trace_id,
                    items[0].session_id,
                    start,
                    end,
                    int((end - start).total_seconds() * 1_000_000_000),
                    len(items),
                    sum(item.status.value == "error" for item in items),
                    sum(item.token_usage.input_tokens or 0 for item in items if item.token_usage),
                    sum(item.token_usage.output_tokens or 0 for item in items if item.token_usage),
                    now_version,
                ]
            )
        await client.insert(
            "trace_summaries",
            trace_rows,
            column_names=[
                "organization_id",
                "project_id",
                "environment_id",
                "trace_id",
                "session_id",
                "start_time",
                "end_time",
                "duration_ns",
                "span_count",
                "error_count",
                "input_tokens",
                "output_tokens",
                "version",
            ],
        )
        session_rows = []
        for organization_id, project_id, environment_id, session_id in sessions:
            aggregate = await client.query(
                """
                SELECT min(start_time), max(end_time), uniqExact(trace_id),
                       uniqExactIf(trace_id, status = 'error')
                FROM canonical_spans FINAL
                WHERE organization_id = {organization_id:UUID}
                  AND project_id = {project_id:UUID}
                  AND environment_id = {environment_id:UUID}
                  AND session_id = {session_id:String}
                """,
                parameters={
                    "organization_id": str(organization_id),
                    "project_id": str(project_id),
                    "environment_id": str(environment_id),
                    "session_id": session_id,
                },
            )
            start, end, trace_count, error_count = aggregate.result_rows[0]
            session_rows.append(
                [
                    str(organization_id),
                    str(project_id),
                    str(environment_id),
                    session_id,
                    start,
                    end,
                    trace_count,
                    error_count,
                    now_version,
                ]
            )
        if session_rows:
            await client.insert(
                "session_summaries",
                session_rows,
                column_names=[
                    "organization_id",
                    "project_id",
                    "environment_id",
                    "session_id",
                    "start_time",
                    "end_time",
                    "trace_count",
                    "error_count",
                    "version",
                ],
            )

    async def get_trace(self, project_id: UUID, trace_id: str) -> list[CanonicalSpan]:
        client = await self._get_client()
        result = await client.query(
            """
            SELECT argMax(span_json, ingest_version)
            FROM canonical_spans
            WHERE project_id = {project_id:UUID} AND trace_id = {trace_id:String}
            GROUP BY event_id
            ORDER BY min(start_time), min(span_id)
            """,
            parameters={"project_id": str(project_id), "trace_id": trace_id},
        )
        return [CanonicalSpan.model_validate_json(row[0]) for row in result.result_rows]

    async def get_session(self, project_id: UUID, session_id: str) -> list[CanonicalSpan]:
        client = await self._get_client()
        result = await client.query(
            """
            SELECT argMax(span_json, ingest_version)
            FROM canonical_spans
            WHERE project_id = {project_id:UUID} AND session_id = {session_id:String}
            GROUP BY event_id
            ORDER BY min(start_time), min(trace_id), min(span_id)
            """,
            parameters={"project_id": str(project_id), "session_id": session_id},
        )
        return [CanonicalSpan.model_validate_json(row[0]) for row in result.result_rows]

    async def list_traces(
        self,
        *,
        project_id: UUID,
        environment_id: UUID | None = None,
        release_id: UUID | None = None,
        status: str | None = None,
        model: str | None = None,
        tool: str | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        client = await self._get_client()
        clauses = ["project_id = {project_id:UUID}"]
        parameters: dict[str, Any] = {
            "project_id": str(project_id),
            "limit": limit,
            "offset": offset,
        }
        if environment_id:
            clauses.append("environment_id = {environment_id:UUID}")
            parameters["environment_id"] = str(environment_id)
        if release_id:
            clauses.append("release_id = {release_id:UUID}")
            parameters["release_id"] = str(release_id)
        if status:
            clauses.append("status = {status:String}")
            parameters["status"] = status
        if model:
            clauses.append("model_name = {model:String}")
            parameters["model"] = model
        if tool:
            clauses.append("tool_name = {tool:String}")
            parameters["tool"] = tool
        if start_time:
            clauses.append("start_time >= {start_time:DateTime64(9, 'UTC')}")
            parameters["start_time"] = start_time
        if end_time:
            clauses.append("start_time <= {end_time:DateTime64(9, 'UTC')}")
            parameters["end_time"] = end_time
        where = " AND ".join(clauses)
        query = f"""
            SELECT trace_id, any(session_id), min(start_time), max(end_time),
                   dateDiff('nanosecond', min(start_time), max(end_time)),
                   uniqExact(event_id), countIf(status = 'error'),
                   sum(input_tokens), sum(output_tokens),
                   anyIf(model_name, model_name != ''), anyIf(tool_name, tool_name != '')
            FROM canonical_spans FINAL
            WHERE {where}
            GROUP BY trace_id
            ORDER BY min(start_time) DESC
            LIMIT {{limit:UInt32}} OFFSET {{offset:UInt32}}
        """
        count_query = f"SELECT uniqExact(trace_id) FROM canonical_spans FINAL WHERE {where}"
        result = await client.query(query, parameters=parameters)
        count = await client.query(count_query, parameters=parameters)
        items = [
            {
                "trace_id": row[0],
                "session_id": row[1],
                "start_time": row[2],
                "end_time": row[3],
                "duration_ns": row[4],
                "span_count": row[5],
                "error_count": row[6],
                "input_tokens": row[7],
                "output_tokens": row[8],
                "model": row[9] or None,
                "tool": row[10] or None,
            }
            for row in result.result_rows
        ]
        total = count.result_rows[0][0] if count.result_rows else 0
        return items, int(total or 0)

    async def latest_trace_id(self, project_id: UUID) -> str | None:
        client = await self._get_client()
        result = await client.query(
            "SELECT argMax(trace_id, start_time) FROM canonical_spans FINAL WHERE project_id = {project_id:UUID}",
            parameters={"project_id": str(project_id)},
        )
        return (result.result_rows[0][0] if result.result_rows else None) or None

    async def overview(
        self, *, project_id: UUID, environment_id: UUID | None, since: datetime
    ) -> dict[str, Any]:
        client = await self._get_client()
        clauses = ["project_id = {project_id:UUID}", "start_time >= {since:DateTime64(9, 'UTC')}"]
        parameters: dict[str, Any] = {"project_id": str(project_id), "since": since}
        if environment_id:
            clauses.append("environment_id = {environment_id:UUID}")
            parameters["environment_id"] = str(environment_id)
        result = await client.query(
            f"""
            SELECT uniqExact(session_id), uniqExact(trace_id),
                   uniqExactIf(trace_id, status = 'error'), countIf(operation_type = 'tool.execute' AND status = 'error'),
                   countIf(operation_type LIKE 'model.%' AND status = 'error'), sum(input_tokens), sum(output_tokens),
                   sum(cost_amount), quantile(0.5)(duration_ns), quantile(0.95)(duration_ns), quantile(0.99)(duration_ns),
                   quantileIf(0.5)(ttft_ns, ttft_ns > 0), quantileIf(0.95)(ttft_ns, ttft_ns > 0)
            FROM canonical_spans FINAL WHERE {" AND ".join(clauses)}
            """,
            parameters=parameters,
        )
        row = result.result_rows[0]
        keys = [
            "sessions",
            "traces",
            "failed_traces",
            "tool_errors",
            "model_errors",
            "input_tokens",
            "output_tokens",
            "cost",
            "p50_latency_ns",
            "p95_latency_ns",
            "p99_latency_ns",
            "p50_ttft_ns",
            "p95_ttft_ns",
        ]
        return dict(zip(keys, row, strict=True))

    async def insert_eval_results(
        self,
        *,
        organization_id: UUID,
        project_id: UUID,
        environment_id: UUID,
        trace_id: str,
        eval_run_id: UUID,
        results: list[EvalResult],
    ) -> None:
        client = await self._get_client()
        version = int(datetime.now(UTC).timestamp() * 1_000_000)
        rows = [
            [
                str(organization_id),
                str(project_id),
                str(environment_id),
                trace_id,
                str(eval_run_id),
                str(
                    uuid5(
                        NAMESPACE_URL,
                        f"runsentry:{eval_run_id}:{result.metric_name}:{result.metric_version}",
                    )
                ),
                result.metric_name,
                result.metric_version,
                result.score,
                result.label,
                result.passed,
                result.confidence,
                result.model_dump_json(),
                datetime.now(UTC),
                version,
            ]
            for result in results
        ]
        await client.insert(
            "eval_results",
            rows,
            column_names=[
                "organization_id",
                "project_id",
                "environment_id",
                "trace_id",
                "eval_run_id",
                "result_id",
                "metric_name",
                "metric_version",
                "score",
                "label",
                "passed",
                "confidence",
                "result_json",
                "created_at",
                "version",
            ],
        )

    async def get_eval_results(self, project_id: UUID, trace_id: str) -> list[EvalResult]:
        client = await self._get_client()
        result = await client.query(
            """
            SELECT argMax(result_json, version)
            FROM eval_results
            WHERE project_id = {project_id:UUID} AND trace_id = {trace_id:String}
            GROUP BY result_id ORDER BY max(created_at)
            """,
            parameters={"project_id": str(project_id), "trace_id": trace_id},
        )
        return [EvalResult.model_validate_json(row[0]) for row in result.result_rows]

    async def get_eval_run_results(self, project_id: UUID, eval_run_id: UUID) -> list[EvalResult]:
        client = await self._get_client()
        result = await client.query(
            """
            SELECT argMax(result_json, version)
            FROM eval_results
            WHERE project_id = {project_id:UUID} AND eval_run_id = {eval_run_id:UUID}
            GROUP BY result_id ORDER BY max(created_at)
            """,
            parameters={"project_id": str(project_id), "eval_run_id": str(eval_run_id)},
        )
        return [EvalResult.model_validate_json(row[0]) for row in result.result_rows]

    @staticmethod
    def _span_row(span: CanonicalSpan) -> list[Any]:
        return [
            str(span.organization_id),
            str(span.project_id),
            str(span.environment_id),
            str(span.release_id) if span.release_id else None,
            span.event_id,
            span.trace_id,
            span.span_id,
            span.parent_span_id or "",
            span.session_id,
            span.operation_type.value,
            span.operation_name,
            span.start_time,
            span.end_time,
            span.duration_ns,
            span.status.value,
            span.model.provider if span.model and span.model.provider else "",
            span.model.model if span.model and span.model.model else "",
            span.tool.name if span.tool and span.tool.name else "",
            span.token_usage.input_tokens
            if span.token_usage and span.token_usage.input_tokens
            else 0,
            span.token_usage.output_tokens
            if span.token_usage and span.token_usage.output_tokens
            else 0,
            float(span.cost.amount) if span.cost and span.cost.amount is not None else 0,
            span.cost.currency if span.cost else "USD",
            span.streaming.time_to_first_token_ns
            if span.streaming and span.streaming.time_to_first_token_ns
            else 0,
            span.model_dump_json(),
            span.ingest_version,
        ]
