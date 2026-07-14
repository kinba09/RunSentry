from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from runsentry_schema import CanonicalSpan, ObjectReference
from runsentry_schema.models import JSONValue


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    DEAD = "dead"


class Job(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: UUID
    queue: str
    payload: dict[str, JSONValue]
    idempotency_key: str
    status: JobStatus
    attempt: int = Field(ge=0)
    max_attempts: int = Field(ge=1)
    available_at: datetime
    lease_expires_at: datetime | None = None
    last_error: str | None = None


class StoredObject(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    reference: ObjectReference
    created: bool


class QueueUnavailableError(RuntimeError):
    pass


class ObjectStore(Protocol):
    async def put_immutable(
        self, *, bucket: str, key: str, body: bytes, content_type: str, sha256: str
    ) -> StoredObject: ...

    async def get(self, reference: ObjectReference) -> bytes: ...


class DurableQueue(Protocol):
    async def enqueue(
        self,
        *,
        queue: str,
        payload: dict[str, JSONValue],
        idempotency_key: str,
        max_attempts: int,
    ) -> UUID: ...

    async def claim(self, *, queue: str, worker_id: str, lease_seconds: int) -> Job | None: ...

    async def complete(self, job_id: UUID, worker_id: str) -> None: ...

    async def fail(self, job_id: UUID, worker_id: str, error: str) -> None: ...


class CanonicalSpanRepository(Protocol):
    async def insert_spans(self, spans: list[CanonicalSpan]) -> None: ...

    async def get_trace(self, project_id: UUID, trace_id: str) -> list[CanonicalSpan]: ...
