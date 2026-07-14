from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from runsentry_canonicalizer.app import create_app
from runsentry_config import Settings
from runsentry_schema import ObjectReference
from runsentry_storage import StoredObject
from runsentry_storage.postgres import ApiKey


class SuccessfulObjectStore:
    async def put_immutable(
        self, *, bucket: str, key: str, body: bytes, content_type: str, sha256: str
    ) -> StoredObject:
        return StoredObject(
            reference=ObjectReference(
                bucket=bucket,
                key=key,
                content_type=content_type,
                size_bytes=len(body),
                sha256=sha256,
            ),
            created=True,
        )


class FailingObjectStore(SuccessfulObjectStore):
    async def put_immutable(
        self, *, bucket: str, key: str, body: bytes, content_type: str, sha256: str
    ) -> StoredObject:
        del bucket, key, body, content_type, sha256
        raise RuntimeError("injected MinIO outage with private payload details")


class FailingSessionContext:
    async def __aenter__(self):  # type: ignore[no-untyped-def]
        raise RuntimeError("injected PostgreSQL outage with private payload details")

    async def __aexit__(self, *args):  # type: ignore[no-untyped-def]
        return False


class FailingSessionFactory:
    def __call__(self) -> FailingSessionContext:
        return FailingSessionContext()


class FailingDatabase:
    session_factory = FailingSessionFactory()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["minio", "postgres"])
async def test_durability_failure_returns_collector_retryable_status(failure: str) -> None:
    app = create_app(Settings())
    dependencies = app.state.dependencies
    real_database = dependencies.database
    if failure == "minio":
        dependencies.object_store = FailingObjectStore()
    else:
        dependencies.object_store = SuccessfulObjectStore()
        dependencies.database = FailingDatabase()

    route = next(route for route in app.routes if getattr(route, "path", None) == "/v1/traces")
    authenticate = route.dependant.dependencies[0].call
    key = ApiKey(
        organization_id=uuid4(),
        project_id=uuid4(),
        environment_id=uuid4(),
        name="test",
        prefix="00000000",
        key_hash="0" * 64,
        is_active=True,
    )
    app.dependency_overrides[authenticate] = lambda: key
    body = await asyncio.to_thread(Path("tests/golden-traces/basic_chat.otlp.pb").read_bytes)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://canonicalizer",
        ) as client:
            response = await client.post(
                "/v1/traces",
                content=body,
                headers={"Content-Type": "application/x-protobuf"},
            )
        assert response.status_code == 503
        assert response.json() == {"detail": "telemetry durability is unavailable"}
        assert "private payload" not in response.text
    finally:
        await real_database.close()
