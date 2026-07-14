from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
import sys
from typing import Any
from uuid import UUID, uuid4

import structlog
from google.protobuf.json_format import MessageToDict
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from prometheus_client import Counter, Gauge, start_http_server
from runsentry_config import Settings
from runsentry_eval import EvalCase, EvalContext, Evaluator, TaskCompletionJudge, builtin_registry
from runsentry_provider import OpenAICompatibleProvider
from runsentry_schema import (
    AdapterContext,
    AdapterRegistry,
    CanonicalTrace,
    GenericOtelAdapter,
    ObjectReference,
    OpenInferenceAdapter,
    RawEnvelope,
    RedactionMetadata,
)
from runsentry_storage import ClickHouseSpanRepository, Database, Job, PostgresQueue, S3ObjectStore
from runsentry_storage.postgres import EvalRun, RawEnvelopeRecord, Release
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from runsentry_worker.content import externalize_oversized_content

logger = structlog.get_logger()
processed = Counter("runsentry_worker_jobs_total", "Worker job outcomes", ["queue", "result"])
active = Gauge("runsentry_worker_active_jobs", "Currently active worker jobs", ["queue"])


def configure_logging(level: str) -> None:
    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=level.upper())
    structlog.configure(
        processors=[
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


class Worker:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.database = Database(settings.database_url)
        self.queue = PostgresQueue(self.database.session_factory)
        self.object_store = S3ObjectStore(
            endpoint_url=settings.s3_endpoint_url,
            access_key=settings.s3_access_key.get_secret_value(),
            secret_key=settings.s3_secret_key.get_secret_value(),
        )
        self.spans = ClickHouseSpanRepository(
            url=settings.clickhouse_url,
            database=settings.clickhouse_database,
            username=settings.clickhouse_user,
            password=settings.clickhouse_password.get_secret_value(),
        )
        self.adapters = AdapterRegistry([OpenInferenceAdapter(), GenericOtelAdapter()])
        self.registry = builtin_registry()
        self.worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid4()}"
        self.stopping = asyncio.Event()

    async def close(self) -> None:
        await self.spans.close()
        await self.database.close()

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        for name in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(name, self.stopping.set)
        start_http_server(self.settings.worker_metrics_port)
        logger.info("worker_started", worker_id=self.worker_id)
        try:
            while not self.stopping.is_set():
                did_work = False
                for queue_name in ("canonicalize", "eval"):
                    job = await self.queue.claim(
                        queue=queue_name,
                        worker_id=self.worker_id,
                        lease_seconds=self.settings.queue_lease_seconds,
                    )
                    if job is None:
                        continue
                    did_work = True
                    await self._run_job(job)
                if not did_work:
                    try:
                        await asyncio.wait_for(
                            self.stopping.wait(), timeout=self.settings.worker_poll_seconds
                        )
                    except TimeoutError:
                        pass
        finally:
            await self.close()
            logger.info("worker_stopped", worker_id=self.worker_id)

    async def _run_job(self, job: Job) -> None:
        active.labels(job.queue).inc()
        try:
            if job.queue == "canonicalize":
                await self._canonicalize(UUID(str(job.payload["envelope_id"])))
            elif job.queue == "eval":
                await self._evaluate(UUID(str(job.payload["eval_run_id"])))
            else:
                raise ValueError(f"unsupported queue: {job.queue}")
            await self.queue.complete(job.id, self.worker_id)
            processed.labels(job.queue, "succeeded").inc()
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"
            logger.exception(
                "worker_job_failed",
                job_id=str(job.id),
                queue=job.queue,
                attempt=job.attempt,
                error_type=type(exc).__name__,
            )
            await self.queue.fail(job.id, self.worker_id, message)
            if job.attempt >= job.max_attempts:
                await self._mark_terminal(job, message)
                processed.labels(job.queue, "dead").inc()
            else:
                processed.labels(job.queue, "retry").inc()
        finally:
            active.labels(job.queue).dec()

    async def _canonicalize(self, envelope_id: UUID) -> None:
        async with self.database.session_factory() as session:
            record = await session.get(RawEnvelopeRecord, envelope_id)
            if record is None:
                raise LookupError(f"raw envelope not found: {envelope_id}")
            reference = ObjectReference(
                bucket=record.object_bucket,
                key=record.object_key,
                content_type="application/x-protobuf",
                size_bytes=record.object_size_bytes,
                sha256=record.sanitized_payload_sha256,
            )
            payload_bytes = await self.object_store.get(reference)
            message = ExportTraceServiceRequest()
            message.ParseFromString(payload_bytes)
            payload = MessageToDict(message)
            release_id = await self._resolve_release(session, record.environment_id, payload)
            redaction = RedactionMetadata.model_validate(
                {
                    field: record.redaction_metadata[field]
                    for field in RedactionMetadata.model_fields
                    if field in record.redaction_metadata
                }
            )
            envelope = RawEnvelope(
                id=record.id,
                organization_id=record.organization_id,
                project_id=record.project_id,
                environment_id=record.environment_id,
                source_format=record.source_format,
                source_schema_version=record.source_schema_version,
                received_at=record.received_at,
                payload_sha256=record.payload_sha256,
                sanitized_payload_sha256=record.sanitized_payload_sha256,
                object_reference=reference,
                payload=payload,
                redaction=redaction,
                idempotency_key=record.idempotency_key,
            )
            context = AdapterContext(
                organization_id=record.organization_id,
                project_id=record.project_id,
                environment_id=record.environment_id,
                release_id=release_id,
                received_at=record.received_at,
            )
            spans = self.adapters.normalize(envelope, context)
            spans = [
                await externalize_oversized_content(
                    span,
                    self.object_store,
                    bucket=self.settings.s3_bucket_content,
                    threshold_bytes=self.settings.large_content_threshold_bytes,
                )
                for span in spans
            ]
            await self.spans.insert_spans(spans)
            record.status = "normalized"
            await session.commit()
        logger.info("envelope_normalized", envelope_id=str(envelope_id), span_count=len(spans))

    async def _evaluate(self, eval_run_id: UUID) -> None:
        async with self.database.session_factory() as session:
            run = await session.get(EvalRun, eval_run_id)
            if run is None:
                raise LookupError(f"eval run not found: {eval_run_id}")
            run.status = "running"
            await session.commit()
            spans = await self.spans.get_trace(run.project_id, run.trace_id)
            if not spans:
                raise LookupError(f"trace not found: {run.trace_id}")
            trace = CanonicalTrace(
                trace_id=run.trace_id,
                session_id=spans[0].session_id,
                organization_id=spans[0].organization_id,
                project_id=spans[0].project_id,
                environment_id=spans[0].environment_id,
                release_id=spans[0].release_id,
                spans=tuple(spans),
            )
            case = EvalCase.model_validate(run.case_json).model_copy(update={"trace": trace})
            results = []
            for evaluator_config in run.evaluator_configs:
                name = str(evaluator_config["name"])
                parameters = dict(evaluator_config.get("parameters", {}))
                evaluator: Evaluator
                if name == TaskCompletionJudge.name:
                    evaluator = TaskCompletionJudge()
                    provider = self._judge_provider()
                    evaluator_model = self.settings.judge_model
                else:
                    evaluator = self.registry.get(name, evaluator_config.get("version"))
                    provider = None
                    evaluator_model = None
                results.append(
                    await evaluator.evaluate(
                        case,
                        EvalContext(
                            parameters=parameters,
                            configuration_version=str(
                                evaluator_config.get("configuration_version", "1")
                            ),
                            provider=provider,
                            evaluator_model=evaluator_model,
                            timeout_seconds=self.settings.judge_timeout_seconds,
                            parse_retries=self.settings.judge_parse_retries,
                        ),
                    )
                )
            await self.spans.insert_eval_results(
                organization_id=trace.organization_id,
                project_id=trace.project_id,
                environment_id=trace.environment_id,
                trace_id=trace.trace_id,
                eval_run_id=run.id,
                results=results,
            )
            run.status = "succeeded"
            run.error = None
            await session.commit()
        logger.info("eval_run_completed", eval_run_id=str(eval_run_id), result_count=len(results))

    def _judge_provider(self) -> OpenAICompatibleProvider:
        if not self.settings.judge_model:
            raise RuntimeError("RUNSENTRY_JUDGE_MODEL must be configured for task_completion")
        return OpenAICompatibleProvider(
            base_url=self.settings.judge_base_url,
            api_key=(
                self.settings.judge_api_key.get_secret_value()
                if self.settings.judge_api_key is not None
                else None
            ),
        )

    async def _mark_terminal(self, job: Job, message: str) -> None:
        async with self.database.session_factory() as session, session.begin():
            if job.queue == "canonicalize":
                envelope_record = await session.get(
                    RawEnvelopeRecord, UUID(str(job.payload["envelope_id"]))
                )
                if envelope_record:
                    envelope_record.status = "dead"
            elif job.queue == "eval":
                eval_record = await session.get(EvalRun, UUID(str(job.payload["eval_run_id"])))
                if eval_record:
                    eval_record.status = "failed"
                    eval_record.error = message[:4000]

    @staticmethod
    async def _resolve_release(
        session: AsyncSession, environment_id: UUID, payload: dict[str, Any]
    ) -> UUID | None:
        version = None
        for resource_group in payload.get("resourceSpans", []):
            for attribute in resource_group.get("resource", {}).get("attributes", []):
                if attribute.get("key") == "service.version":
                    version = attribute.get("value", {}).get("stringValue")
                    break
            if version:
                break
        if not version:
            return None
        existing = await session.scalar(
            select(Release).where(
                Release.environment_id == environment_id, Release.version == version
            )
        )
        if existing:
            return existing.id
        release = Release(environment_id=environment_id, version=version, metadata_json={})
        session.add(release)
        await session.flush()
        return release.id
