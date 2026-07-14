from __future__ import annotations

import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID, uuid4

import structlog
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from runsentry_config import Settings, get_settings
from runsentry_schema import CanonicalSpan, CanonicalTrace
from runsentry_storage import ClickHouseSpanRepository, Database, S3ObjectStore
from runsentry_storage.postgres import (
    AuditLog,
    Dataset,
    DatasetCase,
    DatasetVersion,
    Environment,
    EvalRun,
    JobRecord,
    OrganizationMembership,
    Project,
    Release,
    User,
    UserSession,
)
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from runsentry_api.auth import (
    AuthContext,
    current_auth,
    hash_token,
    new_session_values,
    require_csrf,
    verify_password,
)
from runsentry_api.schemas import (
    AuthResponse,
    DatasetCreate,
    DatasetResponse,
    EnvironmentCreate,
    EnvironmentResponse,
    EvalRunPage,
    EvalRunRequest,
    EvalRunResponse,
    LoginRequest,
    OverviewResponse,
    ProjectCreate,
    ProjectResponse,
    ReleaseResponse,
    SessionDetail,
    TraceDetail,
    TracePage,
    TraceSummary,
    clean_numeric_overview,
)

logger = structlog.get_logger()
requests_total = Counter(
    "runsentry_api_requests_total", "API requests", ["method", "path", "status"]
)
request_duration = Histogram(
    "runsentry_api_request_duration_seconds", "API request latency", ["path"]
)


class Dependencies:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.database = Database(settings.database_url)
        self.spans = ClickHouseSpanRepository(
            url=settings.clickhouse_url,
            database=settings.clickhouse_database,
            username=settings.clickhouse_user,
            password=settings.clickhouse_password.get_secret_value(),
        )
        self.object_store = S3ObjectStore(
            endpoint_url=settings.s3_endpoint_url,
            access_key=settings.s3_access_key.get_secret_value(),
            secret_key=settings.s3_secret_key.get_secret_value(),
        )

    async def close(self) -> None:
        await self.spans.close()
        await self.database.close()


def _configure_logging(level: str) -> None:
    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=level.upper())
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or get_settings()
    _configure_logging(resolved.log_level)
    dependencies = Dependencies(resolved)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await dependencies.close()

    app = FastAPI(
        title="RunSentry API",
        version="1.0.0",
        lifespan=lifespan,
        responses={500: {"description": "Internal error"}},
    )
    app.state.dependencies = dependencies
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved.allowed_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Correlation-ID"],
    )

    @app.middleware("http")
    async def observe(request: Request, call_next):  # type: ignore[no-untyped-def]
        correlation_id = request.headers.get("X-Correlation-ID") or str(uuid4())
        structlog.contextvars.bind_contextvars(correlation_id=correlation_id)
        path = request.url.path
        with request_duration.labels(path).time():
            try:
                response = await call_next(request)
            except Exception:
                logger.exception("unhandled_request_error", method=request.method, path=path)
                response = Response(
                    content='{"detail":"internal server error"}',
                    status_code=500,
                    media_type="application/json",
                )
            response.headers["X-Correlation-ID"] = correlation_id
            requests_total.labels(request.method, path, response.status_code).inc()
        structlog.contextvars.clear_contextvars()
        return response

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    async def ready() -> dict[str, str]:
        try:
            async with dependencies.database.engine.connect() as connection:
                await connection.exec_driver_sql("SELECT 1")
            if not await dependencies.spans.ping():
                raise RuntimeError("ClickHouse ping failed")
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

    @app.post("/api/v1/auth/login", response_model=AuthResponse)
    async def login(body: LoginRequest, response: Response) -> AuthResponse:
        async with dependencies.database.session_factory() as session, session.begin():
            row = (
                await session.execute(
                    select(User, OrganizationMembership)
                    .join(OrganizationMembership, OrganizationMembership.user_id == User.id)
                    .where(func.lower(User.email) == body.email.lower(), User.is_active.is_(True))
                    .limit(1)
                )
            ).first()
            if row is None or not verify_password(row[0].password_hash, body.password):
                raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid email or password")
            user, membership = row
            token, csrf_token, expires_at = new_session_values(resolved.session_ttl_seconds)
            stored = UserSession(
                id=uuid4(),
                user_id=user.id,
                organization_id=membership.organization_id,
                token_hash=hash_token(token),
                csrf_token=csrf_token,
                expires_at=expires_at,
            )
            session.add(stored)
            session.add(
                AuditLog(
                    organization_id=membership.organization_id,
                    actor_user_id=user.id,
                    action="auth.login",
                    target_type="user_session",
                    target_id=str(stored.id),
                    metadata_json={},
                )
            )
        response.set_cookie(
            resolved.session_cookie_name,
            token,
            max_age=resolved.session_ttl_seconds,
            httponly=True,
            secure=resolved.cookie_secure,
            samesite="lax",
            path="/",
        )
        response.set_cookie(
            "runsentry_csrf",
            csrf_token,
            max_age=resolved.session_ttl_seconds,
            httponly=False,
            secure=resolved.cookie_secure,
            samesite="lax",
            path="/",
        )
        return AuthResponse(
            user_id=user.id,
            organization_id=membership.organization_id,
            email=user.email,
            role=membership.role,
            csrf_token=csrf_token,
        )

    @app.get("/api/v1/auth/me", response_model=AuthResponse)
    async def me(auth: Annotated[AuthContext, Depends(current_auth)]) -> AuthResponse:
        return AuthResponse(
            user_id=auth.user_id,
            organization_id=auth.organization_id,
            email=auth.email,
            role=auth.role,
            csrf_token=auth.csrf_token,
        )

    @app.post("/api/v1/auth/logout", status_code=204)
    async def logout(
        response: Response,
        auth: Annotated[AuthContext, Depends(require_csrf)],
    ) -> Response:
        async with dependencies.database.session_factory() as session, session.begin():
            stored = await session.get(UserSession, auth.session_id)
            if stored:
                stored.revoked_at = datetime.now(UTC)
        response.delete_cookie(resolved.session_cookie_name, path="/")
        response.delete_cookie("runsentry_csrf", path="/")
        response.status_code = 204
        return response

    @app.get("/api/v1/projects", response_model=list[ProjectResponse])
    async def list_projects(
        auth: Annotated[AuthContext, Depends(current_auth)],
    ) -> list[ProjectResponse]:
        async with dependencies.database.session_factory() as session:
            projects = list(
                (
                    await session.scalars(
                        select(Project)
                        .where(Project.organization_id == auth.organization_id)
                        .order_by(Project.name)
                    )
                ).all()
            )
            environments = list(
                (
                    await session.scalars(
                        select(Environment)
                        .join(Project, Project.id == Environment.project_id)
                        .where(Project.organization_id == auth.organization_id)
                        .order_by(Environment.name)
                    )
                ).all()
            )
            releases = list(
                (
                    await session.scalars(
                        select(Release)
                        .join(Environment, Environment.id == Release.environment_id)
                        .join(Project, Project.id == Environment.project_id)
                        .where(Project.organization_id == auth.organization_id)
                        .order_by(Release.version)
                    )
                ).all()
            )
        by_project: dict[UUID, list[Environment]] = {}
        for environment in environments:
            by_project.setdefault(environment.project_id, []).append(environment)
        by_environment: dict[UUID, list[Release]] = {}
        for release in releases:
            by_environment.setdefault(release.environment_id, []).append(release)
        return [
            ProjectResponse(
                id=project.id,
                slug=project.slug,
                name=project.name,
                environments=[
                    EnvironmentResponse(
                        id=environment.id,
                        slug=environment.slug,
                        name=environment.name,
                        releases=[
                            ReleaseResponse.model_validate(release)
                            for release in by_environment.get(environment.id, [])
                        ],
                    )
                    for environment in by_project.get(project.id, [])
                ],
            )
            for project in projects
        ]

    @app.post("/api/v1/projects", response_model=ProjectResponse, status_code=201)
    async def create_project(
        body: ProjectCreate,
        auth: Annotated[AuthContext, Depends(require_csrf)],
    ) -> ProjectResponse:
        project = Project(
            organization_id=auth.organization_id,
            slug=body.slug,
            name=body.name,
        )
        try:
            async with dependencies.database.session_factory() as session, session.begin():
                session.add(project)
                await session.flush()
                session.add(
                    AuditLog(
                        organization_id=auth.organization_id,
                        actor_user_id=auth.user_id,
                        action="project.create",
                        target_type="project",
                        target_id=str(project.id),
                        metadata_json={"slug": project.slug},
                    )
                )
        except IntegrityError as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, "project slug already exists") from exc
        return ProjectResponse(id=project.id, slug=project.slug, name=project.name, environments=[])

    @app.post(
        "/api/v1/projects/{project_id}/environments",
        response_model=EnvironmentResponse,
        status_code=201,
    )
    async def create_environment(
        project_id: UUID,
        body: EnvironmentCreate,
        auth: Annotated[AuthContext, Depends(require_csrf)],
    ) -> EnvironmentResponse:
        await _ensure_project(dependencies, auth, project_id)
        environment = Environment(project_id=project_id, slug=body.slug, name=body.name)
        try:
            async with dependencies.database.session_factory() as session, session.begin():
                session.add(environment)
                await session.flush()
                session.add(
                    AuditLog(
                        organization_id=auth.organization_id,
                        actor_user_id=auth.user_id,
                        action="environment.create",
                        target_type="environment",
                        target_id=str(environment.id),
                        metadata_json={"project_id": str(project_id), "slug": environment.slug},
                    )
                )
        except IntegrityError as exc:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "environment slug already exists"
            ) from exc
        return EnvironmentResponse(
            id=environment.id,
            slug=environment.slug,
            name=environment.name,
            releases=[],
        )

    @app.get("/api/v1/projects/{project_id}/traces", response_model=TracePage)
    async def list_traces(
        project_id: UUID,
        auth: Annotated[AuthContext, Depends(current_auth)],
        environment_id: UUID | None = None,
        release_id: UUID | None = None,
        status_filter: str | None = Query(default=None, alias="status"),
        model: str | None = None,
        tool: str | None = None,
        start_time: datetime | None = None,
        end_time: datetime | None = None,
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> TracePage:
        await _ensure_project(dependencies, auth, project_id)
        rows, total = await dependencies.spans.list_traces(
            project_id=project_id,
            environment_id=environment_id,
            release_id=release_id,
            status=status_filter,
            model=model,
            tool=tool,
            start_time=start_time,
            end_time=end_time,
            limit=limit,
            offset=offset,
        )
        return TracePage(
            items=[TraceSummary.model_validate(item) for item in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    @app.get("/api/v1/projects/{project_id}/traces/{trace_id}", response_model=TraceDetail)
    async def trace_detail(
        project_id: UUID,
        trace_id: str,
        auth: Annotated[AuthContext, Depends(current_auth)],
    ) -> TraceDetail:
        await _ensure_project(dependencies, auth, project_id)
        spans = await dependencies.spans.get_trace(project_id, trace_id)
        if not spans:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "trace not found")
        span_ids = {span.span_id for span in spans}
        roots = [span.span_id for span in spans if not span.parent_span_id]
        orphans = [
            span.span_id
            for span in spans
            if span.parent_span_id is not None and span.parent_span_id not in span_ids
        ]
        trace = CanonicalTrace(
            trace_id=trace_id,
            session_id=spans[0].session_id,
            organization_id=spans[0].organization_id,
            project_id=spans[0].project_id,
            environment_id=spans[0].environment_id,
            release_id=spans[0].release_id,
            spans=tuple(spans),
        )
        return TraceDetail(
            trace=trace,
            root_span_ids=roots,
            orphan_span_ids=orphans,
            eval_results=await dependencies.spans.get_eval_results(project_id, trace_id),
        )

    @app.get("/api/v1/projects/{project_id}/sessions/{session_id}", response_model=SessionDetail)
    async def session_detail(
        project_id: UUID,
        session_id: str,
        auth: Annotated[AuthContext, Depends(current_auth)],
    ) -> SessionDetail:
        await _ensure_project(dependencies, auth, project_id)
        spans = await dependencies.spans.get_session(project_id, session_id)
        if not spans:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "session not found")
        grouped: dict[str, list[CanonicalSpan]] = {}
        for span in spans:
            grouped.setdefault(span.trace_id, []).append(span)
        traces = []
        for trace_id, trace_spans in grouped.items():
            first = trace_spans[0]
            traces.append(
                CanonicalTrace(
                    trace_id=trace_id,
                    session_id=session_id,
                    organization_id=first.organization_id,
                    project_id=first.project_id,
                    environment_id=first.environment_id,
                    release_id=first.release_id,
                    spans=tuple(trace_spans),
                )
            )
        traces.sort(key=lambda item: min(span.start_time for span in item.spans))
        return SessionDetail(session_id=session_id, traces=traces)

    @app.get("/api/v1/projects/{project_id}/dashboard/overview", response_model=OverviewResponse)
    async def overview(
        project_id: UUID,
        auth: Annotated[AuthContext, Depends(current_auth)],
        environment_id: UUID | None = None,
        hours: int = Query(default=24, ge=1, le=24 * 365),
    ) -> OverviewResponse:
        await _ensure_project(dependencies, auth, project_id)
        raw = await dependencies.spans.overview(
            project_id=project_id,
            environment_id=environment_id,
            since=datetime.now(UTC) - timedelta(hours=hours),
        )
        return clean_numeric_overview(raw)

    @app.post(
        "/api/v1/projects/{project_id}/eval-runs",
        response_model=EvalRunResponse,
        status_code=202,
    )
    async def create_eval_run(
        project_id: UUID,
        body: EvalRunRequest,
        auth: Annotated[AuthContext, Depends(require_csrf)],
    ) -> EvalRunResponse:
        await _ensure_project(dependencies, auth, project_id)
        trace_id = body.trace_id
        if trace_id == "latest":
            trace_id = await dependencies.spans.latest_trace_id(project_id) or ""
        if not trace_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no trace is available")
        run = EvalRun(
            project_id=project_id,
            trace_id=trace_id,
            case_json=body.case.model_dump(mode="json", exclude={"trace"}),
            evaluator_configs=[item.model_dump(mode="json") for item in body.evaluators],
            status="pending",
        )
        async with dependencies.database.session_factory() as session, session.begin():
            session.add(run)
            await session.flush()
            session.add(
                JobRecord(
                    queue="eval",
                    payload={"eval_run_id": str(run.id)},
                    idempotency_key=f"eval:{run.id}",
                    max_attempts=resolved.queue_max_attempts,
                    available_at=datetime.now(UTC),
                )
            )
            session.add(
                AuditLog(
                    organization_id=auth.organization_id,
                    actor_user_id=auth.user_id,
                    action="eval.run.create",
                    target_type="eval_run",
                    target_id=str(run.id),
                    metadata_json={"project_id": str(project_id), "trace_id": trace_id},
                )
            )
        return EvalRunResponse.model_validate(run)

    @app.get(
        "/api/v1/projects/{project_id}/eval-runs/{eval_run_id}", response_model=EvalRunResponse
    )
    async def get_eval_run(
        project_id: UUID,
        eval_run_id: UUID,
        auth: Annotated[AuthContext, Depends(current_auth)],
    ) -> EvalRunResponse:
        await _ensure_project(dependencies, auth, project_id)
        async with dependencies.database.session_factory() as session:
            run = await session.get(EvalRun, eval_run_id)
        if run is None or run.project_id != project_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "eval run not found")
        results = (
            await dependencies.spans.get_eval_run_results(project_id, run.id)
            if run.status == "succeeded"
            else []
        )
        return EvalRunResponse(
            id=run.id,
            project_id=run.project_id,
            trace_id=run.trace_id,
            status=run.status,
            error=run.error,
            created_at=run.created_at,
            updated_at=run.updated_at,
            results=results,
        )

    @app.get("/api/v1/projects/{project_id}/eval-runs", response_model=EvalRunPage)
    async def list_eval_runs(
        project_id: UUID,
        auth: Annotated[AuthContext, Depends(current_auth)],
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> EvalRunPage:
        await _ensure_project(dependencies, auth, project_id)
        async with dependencies.database.session_factory() as session:
            runs = list(
                (
                    await session.scalars(
                        select(EvalRun)
                        .where(EvalRun.project_id == project_id)
                        .order_by(EvalRun.created_at.desc())
                        .limit(limit)
                        .offset(offset)
                    )
                ).all()
            )
            total = int(
                await session.scalar(
                    select(func.count(EvalRun.id)).where(EvalRun.project_id == project_id)
                )
                or 0
            )
        return EvalRunPage(
            items=[EvalRunResponse.model_validate(run) for run in runs],
            total=total,
            limit=limit,
            offset=offset,
        )

    @app.get("/api/v1/projects/{project_id}/datasets", response_model=list[DatasetResponse])
    async def list_datasets(
        project_id: UUID,
        auth: Annotated[AuthContext, Depends(current_auth)],
    ) -> list[DatasetResponse]:
        await _ensure_project(dependencies, auth, project_id)
        async with dependencies.database.session_factory() as session:
            datasets = list(
                (
                    await session.scalars(select(Dataset).where(Dataset.project_id == project_id))
                ).all()
            )
            responses = []
            for dataset in datasets:
                versions = list(
                    (
                        await session.scalars(
                            select(DatasetVersion).where(DatasetVersion.dataset_id == dataset.id)
                        )
                    ).all()
                )
                count = await session.scalar(
                    select(func.count(DatasetCase.id))
                    .join(DatasetVersion, DatasetVersion.id == DatasetCase.dataset_version_id)
                    .where(DatasetVersion.dataset_id == dataset.id)
                )
                responses.append(
                    DatasetResponse(
                        id=dataset.id,
                        name=dataset.name,
                        description=dataset.description,
                        created_at=dataset.created_at,
                        updated_at=dataset.updated_at,
                        versions=[version.version for version in versions],
                        case_count=int(count or 0),
                    )
                )
        return responses

    @app.post(
        "/api/v1/projects/{project_id}/datasets",
        response_model=DatasetResponse,
        status_code=201,
    )
    async def create_dataset(
        project_id: UUID,
        body: DatasetCreate,
        auth: Annotated[AuthContext, Depends(require_csrf)],
    ) -> DatasetResponse:
        await _ensure_project(dependencies, auth, project_id)
        dataset = Dataset(project_id=project_id, name=body.name, description=body.description)
        try:
            async with dependencies.database.session_factory() as session, session.begin():
                session.add(dataset)
                await session.flush()
                version = DatasetVersion(dataset_id=dataset.id, version=body.version)
                session.add(version)
                await session.flush()
                session.add_all(
                    [
                        DatasetCase(
                            dataset_version_id=version.id,
                            case_key=case.id,
                            case_json=case.model_dump(mode="json"),
                        )
                        for case in body.cases
                    ]
                )
        except IntegrityError as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, "dataset or case already exists") from exc
        return DatasetResponse(
            id=dataset.id,
            name=dataset.name,
            description=dataset.description,
            created_at=dataset.created_at,
            updated_at=dataset.updated_at,
            versions=[body.version],
            case_count=len(body.cases),
        )

    return app


async def _ensure_project(
    dependencies: Dependencies, auth: AuthContext, project_id: UUID
) -> Project:
    async with dependencies.database.session_factory() as session:
        project = await session.scalar(
            select(Project).where(
                Project.id == project_id, Project.organization_id == auth.organization_id
            )
        )
    if project is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "project not found")
    return project
