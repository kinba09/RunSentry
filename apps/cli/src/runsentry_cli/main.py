from __future__ import annotations

import asyncio
import hashlib
import os
import secrets
import time
from pathlib import Path
from typing import Annotated

import httpx
import typer
import yaml
from argon2 import PasswordHasher
from runsentry_config import get_settings
from runsentry_eval import EvalCase
from runsentry_storage import Database
from runsentry_storage.postgres import (
    ApiKey,
    AuditLog,
    Environment,
    Organization,
    OrganizationMembership,
    Project,
    User,
)
from sqlalchemy import select

app = typer.Typer(help="RunSentry administration CLI", no_args_is_help=True)
eval_app = typer.Typer(help="Run native offline evaluations", no_args_is_help=True)
app.add_typer(eval_app, name="eval")


def _update_env(path: Path, values: dict[str, str]) -> None:
    existing: dict[str, str] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            if line and not line.lstrip().startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                existing[key] = value
    existing.update(values)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        "\n".join(f"{key}={value}" for key, value in sorted(existing.items())) + "\n"
    )
    temporary.chmod(0o600)
    temporary.replace(path)


@app.command()
def bootstrap(
    write_env: Annotated[Path | None, typer.Option(help="Update a local environment file")] = None,
    organization: Annotated[str, typer.Option(envvar="RUNSENTRY_BOOTSTRAP_ORG")] = "local",
    project: Annotated[str, typer.Option(envvar="RUNSENTRY_BOOTSTRAP_PROJECT")] = "runsentry-demo",
    environment: Annotated[
        str, typer.Option(envvar="RUNSENTRY_BOOTSTRAP_ENVIRONMENT")
    ] = "development",
    admin_email: Annotated[str, typer.Option(envvar="RUNSENTRY_ADMIN_EMAIL")] = "admin@localhost",
    admin_password: Annotated[
        str | None, typer.Option(envvar="RUNSENTRY_ADMIN_PASSWORD", hide_input=True)
    ] = None,
) -> None:
    """Create the initial owner, project, environment, and collector key."""
    settings = get_settings()
    password = admin_password or secrets.token_urlsafe(24)

    async def execute() -> tuple[str | None, bool]:
        database = Database(settings.database_url)
        ingestion_key: str | None = None
        created_user = False
        try:
            async with database.session_factory() as session, session.begin():
                org = await session.scalar(
                    select(Organization).where(Organization.slug == organization)
                )
                if org is None:
                    org = Organization(
                        slug=organization, name=organization.replace("-", " ").title()
                    )
                    session.add(org)
                    await session.flush()
                user = await session.scalar(select(User).where(User.email == admin_email.lower()))
                if user is None:
                    user = User(
                        email=admin_email.lower(),
                        password_hash=PasswordHasher().hash(password),
                        is_active=True,
                    )
                    session.add(user)
                    await session.flush()
                    created_user = True
                membership = await session.scalar(
                    select(OrganizationMembership).where(
                        OrganizationMembership.organization_id == org.id,
                        OrganizationMembership.user_id == user.id,
                    )
                )
                if membership is None:
                    session.add(
                        OrganizationMembership(
                            organization_id=org.id, user_id=user.id, role="owner"
                        )
                    )
                project_record = await session.scalar(
                    select(Project).where(
                        Project.organization_id == org.id, Project.slug == project
                    )
                )
                if project_record is None:
                    project_record = Project(
                        organization_id=org.id,
                        slug=project,
                        name=project.replace("-", " ").title(),
                    )
                    session.add(project_record)
                    await session.flush()
                environment_record = await session.scalar(
                    select(Environment).where(
                        Environment.project_id == project_record.id, Environment.slug == environment
                    )
                )
                if environment_record is None:
                    environment_record = Environment(
                        project_id=project_record.id,
                        slug=environment,
                        name=environment.replace("-", " ").title(),
                    )
                    session.add(environment_record)
                    await session.flush()
                existing_key = await session.scalar(
                    select(ApiKey).where(
                        ApiKey.environment_id == environment_record.id,
                        ApiKey.name == "local-collector",
                        ApiKey.is_active.is_(True),
                    )
                )
                existing_raw = os.environ.get("RUNSENTRY_INGESTION_KEY")
                if existing_key and existing_raw:
                    if hashlib.sha256(existing_raw.encode()).hexdigest() == existing_key.key_hash:
                        ingestion_key = existing_raw
                elif existing_key is None:
                    prefix = secrets.token_hex(4)
                    ingestion_key = f"rs_ing_{prefix}.{secrets.token_urlsafe(32)}"
                    session.add(
                        ApiKey(
                            organization_id=org.id,
                            project_id=project_record.id,
                            environment_id=environment_record.id,
                            name="local-collector",
                            prefix=prefix,
                            key_hash=hashlib.sha256(ingestion_key.encode()).hexdigest(),
                            is_active=True,
                        )
                    )
                session.add(
                    AuditLog(
                        organization_id=org.id,
                        actor_user_id=user.id,
                        action="system.bootstrap",
                        target_type="project",
                        target_id=str(project_record.id),
                        metadata_json={"environment_id": str(environment_record.id)},
                    )
                )
        finally:
            await database.close()
        return ingestion_key, created_user

    ingestion_key, created_user = asyncio.run(execute())
    values = {"RUNSENTRY_ADMIN_EMAIL": admin_email}
    if created_user:
        values["RUNSENTRY_ADMIN_PASSWORD"] = password
    if ingestion_key:
        values["RUNSENTRY_INGESTION_KEY"] = ingestion_key
    if write_env:
        _update_env(write_env, values)
        typer.echo(f"Updated {write_env} with mode 0600.")
    typer.echo(f"Admin email: {admin_email}")
    if created_user:
        typer.echo(f"Admin password (shown once): {password}")
    if ingestion_key:
        typer.echo(f"Ingestion key (shown once): {ingestion_key}")
    else:
        typer.echo("Bootstrap already exists; retained the existing ingestion key.")


@eval_app.command("run")
def eval_run(
    case: Annotated[Path, typer.Option(exists=True, dir_okay=False, readable=True)],
    trace_id: Annotated[str, typer.Option()],
    wait: Annotated[bool, typer.Option(help="Wait for worker completion")] = False,
    api_url: Annotated[str, typer.Option(envvar="RUNSENTRY_API_URL")] = "http://localhost:8000",
    project_id: Annotated[str | None, typer.Option(envvar="RUNSENTRY_PROJECT_ID")] = None,
) -> None:
    """Run configured evaluators against an existing recorded trace."""
    document = yaml.safe_load(case.read_text())
    if not isinstance(document, dict):
        raise typer.BadParameter("case file must contain a mapping")
    eval_case = EvalCase.model_validate(document.get("case", document))
    evaluators = document.get("evaluators")
    if not isinstance(evaluators, list) or not evaluators:
        raise typer.BadParameter("case file requires a non-empty evaluators list")
    email = os.environ.get("RUNSENTRY_ADMIN_EMAIL")
    password = os.environ.get("RUNSENTRY_ADMIN_PASSWORD")
    if not email or not password:
        raise typer.BadParameter("RUNSENTRY_ADMIN_EMAIL and RUNSENTRY_ADMIN_PASSWORD are required")
    with httpx.Client(base_url=api_url, timeout=30) as client:
        login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
        login.raise_for_status()
        auth = login.json()
        if project_id is None:
            projects = client.get("/api/v1/projects")
            projects.raise_for_status()
            items = projects.json()
            if not items:
                raise typer.BadParameter("no project is available")
            project_id = items[0]["id"]
        response = client.post(
            f"/api/v1/projects/{project_id}/eval-runs",
            headers={"X-CSRF-Token": auth["csrf_token"]},
            json={
                "trace_id": trace_id,
                "case": eval_case.model_dump(mode="json"),
                "evaluators": evaluators,
            },
        )
        response.raise_for_status()
        run = response.json()
        typer.echo(f"Eval run {run['id']} queued for trace {run['trace_id']}.")
        if not wait:
            return
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            result = client.get(f"/api/v1/projects/{project_id}/eval-runs/{run['id']}")
            result.raise_for_status()
            run = result.json()
            if run["status"] in {"succeeded", "failed"}:
                break
            time.sleep(0.5)
        else:
            typer.echo("Timed out waiting for eval completion.", err=True)
            raise typer.Exit(2)
    if run["status"] != "succeeded":
        typer.echo(run.get("error") or "Eval execution failed.", err=True)
        raise typer.Exit(2)
    required = {str(item["name"]) for item in evaluators if item.get("required", True)}
    failed = []
    for result in run["results"]:
        typer.echo(
            f"{result['metric_name']}: {result['label']} — {result.get('explanation') or ''}"
        )
        if result["metric_name"] in required and result.get("passed") is not True:
            failed.append(result["metric_name"])
    if failed:
        typer.echo(f"Required gates failed: {', '.join(sorted(failed))}", err=True)
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
