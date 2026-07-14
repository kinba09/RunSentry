from __future__ import annotations

import hashlib
import hmac
import re
import zlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import uuid4

import structlog
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from google.protobuf.json_format import MessageToDict, ParseDict
from google.protobuf.message import DecodeError
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from runsentry_config import Settings, get_settings
from runsentry_storage import Database, S3ObjectStore
from runsentry_storage.postgres import ApiKey, JobRecord, RawEnvelopeRecord
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from runsentry_canonicalizer.logging import configure_logging
from runsentry_canonicalizer.redaction import Redactor

logger = structlog.get_logger()
accepted = Counter("runsentry_otlp_requests_total", "Accepted OTLP requests", ["result"])
payload_size = Histogram("runsentry_otlp_payload_bytes", "OTLP request payload size")


class Dependencies:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.database = Database(settings.database_url)
        self.object_store = S3ObjectStore(
            endpoint_url=settings.s3_endpoint_url,
            access_key=settings.s3_access_key.get_secret_value(),
            secret_key=settings.s3_secret_key.get_secret_value(),
        )

    async def close(self) -> None:
        await self.database.close()


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or get_settings()
    configure_logging(resolved.log_level)
    dependencies = Dependencies(resolved)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await dependencies.object_store.ensure_bucket(resolved.s3_bucket_raw)
        await dependencies.object_store.ensure_bucket(resolved.s3_bucket_content)
        if resolved.retain_unredacted_raw:
            await dependencies.object_store.ensure_bucket(resolved.s3_bucket_original)
        yield
        await dependencies.close()

    app = FastAPI(title="RunSentry Canonicalizer", version="1.0.0", lifespan=lifespan)
    app.state.dependencies = dependencies

    @app.exception_handler(Exception)
    async def unavailable(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "request_failed",
            path=request.url.path,
            error_type=type(exc).__name__,
        )
        if request.url.path == "/v1/traces":
            accepted.labels("durability_unavailable").inc()
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"detail": "telemetry durability is unavailable"},
            )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "internal server error"},
        )

    @app.middleware("http")
    async def correlation(request: Request, call_next):  # type: ignore[no-untyped-def]
        correlation_id = request.headers.get("X-Correlation-ID") or str(uuid4())
        structlog.contextvars.bind_contextvars(correlation_id=correlation_id)
        try:
            response = await call_next(request)
            response.headers["X-Correlation-ID"] = correlation_id
            return response
        finally:
            structlog.contextvars.clear_contextvars()

    async def authenticate(
        authorization: Annotated[str | None, Header()] = None,
    ) -> ApiKey:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing ingestion key")
        raw = authorization.removeprefix("Bearer ").strip()
        match = re.fullmatch(r"rs_ing_([0-9a-f]{8})\.[A-Za-z0-9_-]{32,}", raw)
        if match is None:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid ingestion key")
        prefix = match.group(1)
        async with dependencies.database.session_factory() as session, session.begin():
            record = await session.scalar(
                select(ApiKey).where(ApiKey.prefix == prefix, ApiKey.is_active.is_(True))
            )
            now = datetime.now(UTC)
            if (
                record is None
                or (record.expires_at is not None and record.expires_at <= now)
                or not hmac.compare_digest(
                    record.key_hash, hashlib.sha256(raw.encode()).hexdigest()
                )
            ):
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid ingestion key")
            record.last_used_at = now
            return record

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    async def ready() -> dict[str, str]:
        try:
            async with dependencies.database.engine.connect() as connection:
                await connection.exec_driver_sql("SELECT 1")
            for bucket in (resolved.s3_bucket_raw, resolved.s3_bucket_content):
                if not await dependencies.object_store.bucket_exists(bucket):
                    raise RuntimeError(f"object bucket is unavailable: {bucket}")
            return {"status": "ready"}
        except Exception as exc:
            logger.warning("readiness_failed", error_type=type(exc).__name__)
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "not ready") from exc

    @app.get("/metrics")
    async def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.post("/v1/traces")
    async def ingest_traces(
        request: Request,
        key: ApiKey = Depends(authenticate),  # noqa: B008 - FastAPI dependency declaration
    ) -> Response:
        content_type = request.headers.get("content-type", "").split(";", 1)[0]
        if content_type != "application/x-protobuf":
            accepted.labels("unsupported_media_type").inc()
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "OTLP protobuf is required")
        encoded_body = await _read_bounded(request, resolved.maximum_payload_bytes)
        body = _decode_body(
            encoded_body,
            request.headers.get("content-encoding", "identity"),
            resolved.maximum_payload_bytes,
        )
        payload_size.observe(len(body))
        original_sha = hashlib.sha256(body).hexdigest()
        message = ExportTraceServiceRequest()
        try:
            message.ParseFromString(body)
        except DecodeError as exc:
            accepted.labels("malformed").inc()
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "malformed OTLP protobuf") from exc
        data = MessageToDict(message)
        outcome = Redactor(resolved.redaction, resolved.content_capture_mode).redact(data)
        sanitized_message = ExportTraceServiceRequest()
        ParseDict(outcome.payload, sanitized_message)
        sanitized = sanitized_message.SerializeToString(deterministic=True)
        sanitized_sha = hashlib.sha256(sanitized).hexdigest()
        received_at = datetime.now(UTC)
        object_key = (
            f"raw/{key.organization_id}/{key.project_id}/{received_at:%Y/%m/%d}/"
            f"{sanitized_sha}.otlp.pb"
        )
        stored = await dependencies.object_store.put_immutable(
            bucket=resolved.s3_bucket_raw,
            key=object_key,
            body=sanitized,
            content_type="application/x-protobuf",
            sha256=sanitized_sha,
        )
        original_stored = None
        if resolved.retain_unredacted_raw:
            original_key = (
                f"original/{key.organization_id}/{key.project_id}/{received_at:%Y/%m/%d}/"
                f"{original_sha}.otlp.pb"
            )
            original_stored = await dependencies.object_store.put_immutable(
                bucket=resolved.s3_bucket_original,
                key=original_key,
                body=body,
                content_type="application/x-protobuf",
                sha256=original_sha,
            )
        envelope_id = uuid4()
        idempotency_key = hashlib.sha256(f"{key.project_id}:{original_sha}".encode()).hexdigest()
        metadata: dict[str, Any] = {
            "policy_version": resolved.redaction.version,
            "original_sha256": original_sha,
            "detection_types": list(outcome.detection_types),
            "replacements": outcome.replacements,
        }
        try:
            async with dependencies.database.session_factory() as session, session.begin():
                existing = await session.scalar(
                    select(RawEnvelopeRecord.id).where(
                        RawEnvelopeRecord.project_id == key.project_id,
                        RawEnvelopeRecord.idempotency_key == idempotency_key,
                    )
                )
                if existing is None:
                    session.add(
                        RawEnvelopeRecord(
                            id=envelope_id,
                            organization_id=key.organization_id,
                            project_id=key.project_id,
                            environment_id=key.environment_id,
                            source_format="otlp",
                            source_schema_version="1.0.0",
                            payload_sha256=original_sha,
                            sanitized_payload_sha256=sanitized_sha,
                            object_bucket=stored.reference.bucket,
                            object_key=stored.reference.key,
                            object_size_bytes=stored.reference.size_bytes,
                            original_object_bucket=(
                                original_stored.reference.bucket if original_stored else None
                            ),
                            original_object_key=(
                                original_stored.reference.key if original_stored else None
                            ),
                            original_object_size_bytes=(
                                original_stored.reference.size_bytes if original_stored else None
                            ),
                            original_object_sha256=original_sha if original_stored else None,
                            idempotency_key=idempotency_key,
                            redaction_metadata=metadata,
                            privacy_policy_version=resolved.privacy_policy_version,
                            retention_until=received_at
                            + timedelta(days=resolved.raw_retention_days),
                            original_retention_until=(
                                received_at + timedelta(days=resolved.original_retention_days)
                                if original_stored
                                else None
                            ),
                            received_at=received_at,
                        )
                    )
                    session.add(
                        JobRecord(
                            queue="canonicalize",
                            payload={"envelope_id": str(envelope_id)},
                            idempotency_key=f"canonicalize:{envelope_id}",
                            max_attempts=resolved.queue_max_attempts,
                            available_at=received_at,
                        )
                    )
        except IntegrityError:
            logger.info(
                "duplicate_envelope",
                project_id=str(key.project_id),
                idempotency_key=idempotency_key,
            )
        accepted.labels("accepted").inc()
        logger.info(
            "otlp_envelope_accepted",
            envelope_id=str(envelope_id),
            project_id=str(key.project_id),
            bytes=len(body),
            redactions=outcome.replacements,
        )
        response = ExportTraceServiceResponse().SerializeToString(deterministic=True)
        return Response(response, media_type="application/x-protobuf")

    return app


async def _read_bounded(request: Request, maximum: int) -> bytes:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            declared_length = int(content_length)
        except ValueError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid content length") from exc
        if declared_length > maximum:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "payload is too large")
    chunks = bytearray()
    async for chunk in request.stream():
        chunks.extend(chunk)
        if len(chunks) > maximum:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "payload is too large")
    return bytes(chunks)


def _decode_body(body: bytes, encoding: str, maximum: int) -> bytes:
    normalized = encoding.strip().lower()
    if normalized in {"", "identity"}:
        return body
    if normalized != "gzip":
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "unsupported content encoding")
    try:
        decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
        decoded = decoder.decompress(body, maximum + 1)
        if len(decoded) > maximum or decoder.unconsumed_tail:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "payload is too large")
        decoded += decoder.flush(maximum + 1 - len(decoded))
    except zlib.error as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid gzip body") from exc
    if len(decoded) > maximum:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "payload is too large")
    if not decoder.eof:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid gzip body")
    return decoded
