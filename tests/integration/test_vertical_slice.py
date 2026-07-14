from __future__ import annotations

import asyncio
import hashlib
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from conftest import make_span
from runsentry_config import Settings
from runsentry_schema import ObjectReference
from runsentry_storage import ClickHouseSpanRepository, Database, PostgresQueue, S3ObjectStore
from runsentry_storage.postgres import JobRecord, RawEnvelopeRecord
from sqlalchemy import func, select, update

pytestmark = pytest.mark.integration


def settings() -> Settings:
    return Settings()


@pytest.mark.asyncio
async def test_postgres_queue_leases_retry_and_dead_letter_metadata() -> None:
    resolved = settings()
    database = Database(resolved.database_url)
    queue = PostgresQueue(database.session_factory)
    key = f"integration:{uuid4()}"
    try:
        job_id = await queue.enqueue(
            queue="integration",
            payload={"value": "safe"},
            idempotency_key=key,
            max_attempts=2,
        )
        assert (
            await queue.enqueue(
                queue="integration",
                payload={"value": "safe"},
                idempotency_key=key,
                max_attempts=2,
            )
            == job_id
        )
        claimed = await queue.claim(queue="integration", worker_id="worker-a", lease_seconds=5)
        assert claimed is not None and claimed.attempt == 1
        await queue.fail(job_id, "worker-a", "injected failure")
        async with database.session_factory() as session, session.begin():
            record = await session.get(JobRecord, job_id)
            assert record is not None
            assert record.status == "pending"
            assert record.last_error == "injected failure"
            await session.execute(
                update(JobRecord)
                .where(JobRecord.id == job_id)
                .values(available_at=datetime.now(UTC))
            )
        reclaimed = await queue.claim(queue="integration", worker_id="worker-b", lease_seconds=5)
        assert reclaimed is not None and reclaimed.attempt == 2
        await queue.fail(job_id, "worker-b", "terminal injected failure")
        async with database.session_factory() as session:
            record = await session.get(JobRecord, job_id)
            assert record is not None
            assert record.status == "dead"
            assert record.last_error == "terminal injected failure"
    finally:
        await database.close()


@pytest.mark.asyncio
async def test_expired_worker_lease_is_recovered_after_an_injected_crash() -> None:
    resolved = settings()
    database = Database(resolved.database_url)
    queue = PostgresQueue(database.session_factory)
    try:
        job_id = await queue.enqueue(
            queue="integration-crash",
            payload={"value": "safe"},
            idempotency_key=f"integration-crash:{uuid4()}",
            max_attempts=3,
        )
        abandoned = await queue.claim(
            queue="integration-crash", worker_id="worker-that-crashed", lease_seconds=5
        )
        assert abandoned is not None and abandoned.attempt == 1
        async with database.session_factory() as session, session.begin():
            await session.execute(
                update(JobRecord)
                .where(JobRecord.id == job_id)
                .values(lease_expires_at=datetime.now(UTC) - timedelta(seconds=1))
            )
        recovered = await queue.claim(
            queue="integration-crash", worker_id="replacement-worker", lease_seconds=5
        )
        assert recovered is not None and recovered.id == job_id and recovered.attempt == 2
        await queue.complete(job_id, "replacement-worker")
    finally:
        await database.close()


@pytest.mark.asyncio
async def test_minio_immutable_round_trip() -> None:
    resolved = settings()
    store = S3ObjectStore(
        endpoint_url=resolved.s3_endpoint_url,
        access_key=resolved.s3_access_key.get_secret_value(),
        secret_key=resolved.s3_secret_key.get_secret_value(),
    )
    await store.ensure_bucket(resolved.s3_bucket_content)
    body = b"sanitized integration content"
    digest = hashlib.sha256(body).hexdigest()
    key = f"integration/{digest}"
    first = await store.put_immutable(
        bucket=resolved.s3_bucket_content,
        key=key,
        body=body,
        content_type="text/plain",
        sha256=digest,
    )
    second = await store.put_immutable(
        bucket=resolved.s3_bucket_content,
        key=key,
        body=body,
        content_type="text/plain",
        sha256=digest,
    )
    assert await store.get(first.reference) == body
    assert second.created is False


@pytest.mark.asyncio
async def test_clickhouse_duplicate_delivery_is_logically_idempotent() -> None:
    resolved = settings()
    repository = ClickHouseSpanRepository(
        url=resolved.clickhouse_url,
        database=resolved.clickhouse_database,
        username=resolved.clickhouse_user,
        password=resolved.clickhouse_password.get_secret_value(),
    )
    project_id = uuid4()
    trace_id = uuid4().hex
    tenant_id = uuid4()
    span = make_span("integration-span").model_copy(
        update={
            "event_id": hashlib.sha256(trace_id.encode()).hexdigest(),
            "trace_id": trace_id,
            "session_id": trace_id,
            "organization_id": tenant_id,
            "project_id": project_id,
            "environment_id": uuid4(),
            "ingest_version": 1,
        }
    )
    try:
        await repository.insert_spans([span])
        await repository.insert_spans([span])
        stored = await repository.get_trace(project_id, trace_id)
        rows, total = await repository.list_traces(project_id=project_id)
        matching = next(item for item in rows if item["trace_id"] == trace_id)
        assert len(stored) == 1
        assert matching["span_count"] == 1
        assert total >= 1
    finally:
        await repository.close()


@pytest.mark.asyncio
async def test_canonicalizer_rejects_malformed_and_persists_only_sanitized_payload() -> None:
    resolved = settings()
    ingestion_key = os.environ["RUNSENTRY_INGESTION_KEY"]
    canonicalizer_url = os.environ.get("RUNSENTRY_CANONICALIZER_URL", "http://canonicalizer:8001")
    headers = {
        "Authorization": f"Bearer {ingestion_key}",
        "Content-Type": "application/x-protobuf",
    }
    body = await asyncio.to_thread(Path("tests/golden-traces/redacted_payload.otlp.pb").read_bytes)
    digest = hashlib.sha256(body).hexdigest()
    async with httpx.AsyncClient(base_url=canonicalizer_url, timeout=30) as client:
        malformed = await client.post("/v1/traces", content=b"not-protobuf", headers=headers)
        assert malformed.status_code == 400
        first = await client.post("/v1/traces", content=body, headers=headers)
        second = await client.post("/v1/traces", content=body, headers=headers)
        assert first.status_code == second.status_code == 200

    database = Database(resolved.database_url)
    store = S3ObjectStore(
        endpoint_url=resolved.s3_endpoint_url,
        access_key=resolved.s3_access_key.get_secret_value(),
        secret_key=resolved.s3_secret_key.get_secret_value(),
    )
    try:
        async with database.session_factory() as session:
            record = await session.scalar(
                select(RawEnvelopeRecord).where(RawEnvelopeRecord.payload_sha256 == digest)
            )
            count = await session.scalar(
                select(func.count(RawEnvelopeRecord.id)).where(
                    RawEnvelopeRecord.payload_sha256 == digest
                )
            )
        assert record is not None
        assert count == 1
        assert record.original_object_key is None
        sanitized = await store.get(
            ObjectReference(
                bucket=record.object_bucket,
                key=record.object_key,
                content_type="application/x-protobuf",
                size_bytes=record.object_size_bytes,
                sha256=record.sanitized_payload_sha256,
            )
        )
        assert b"person@example.com" not in sanitized
        assert b"very-secret" not in sanitized
    finally:
        await database.close()
