from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from runsentry_config import Settings
from runsentry_storage import Job, JobStatus
from runsentry_worker.worker import Worker


class RecordingQueue:
    def __init__(self) -> None:
        self.failed: tuple | None = None  # type: ignore[type-arg]

    async def complete(self, job_id, worker_id) -> None:  # type: ignore[no-untyped-def]
        raise AssertionError("a failed ClickHouse job must not complete")

    async def fail(self, job_id, worker_id, error) -> None:  # type: ignore[no-untyped-def]
        self.failed = (job_id, worker_id, error)


async def test_clickhouse_failure_leaves_canonicalization_retryable(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    worker = Worker(Settings())
    queue = RecordingQueue()
    worker.queue = queue  # type: ignore[assignment]

    async def injected_failure(envelope_id) -> None:  # type: ignore[no-untyped-def]
        del envelope_id
        raise RuntimeError("injected ClickHouse outage")

    monkeypatch.setattr(worker, "_canonicalize", injected_failure)
    job = Job(
        id=uuid4(),
        queue="canonicalize",
        payload={"envelope_id": str(uuid4())},
        idempotency_key="fault-injection",
        status=JobStatus.RUNNING,
        attempt=1,
        max_attempts=3,
        available_at=datetime.now(UTC),
    )
    try:
        await worker._run_job(job)
        assert queue.failed is not None
        assert queue.failed[0] == job.id
        assert queue.failed[1] == worker.worker_id
        assert queue.failed[2] == "RuntimeError: injected ClickHouse outage"
    finally:
        await worker.close()
