from __future__ import annotations

import argparse
import asyncio
import hashlib
from pathlib import Path

import clickhouse_connect
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine


async def migrate_postgres(database_url: str) -> None:
    engine = create_async_engine(database_url)
    migrations = Path(__file__).resolve().parents[4] / "deploy" / "postgres" / "migrations"
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "CREATE TABLE IF NOT EXISTS runsentry_schema_migrations "
                "(version TEXT PRIMARY KEY, checksum TEXT NOT NULL, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
            )
        )
        for path in sorted(migrations.glob("*.sql")):
            body = path.read_text()
            checksum = hashlib.sha256(body.encode()).hexdigest()
            current = await connection.scalar(
                text("SELECT checksum FROM runsentry_schema_migrations WHERE version = :version"),
                {"version": path.name},
            )
            if current:
                if current != checksum:
                    raise RuntimeError(f"migration checksum changed: {path.name}")
                continue
            for statement in body.split("-- statement-break"):
                if statement.strip():
                    await connection.execute(text(statement))
            await connection.execute(
                text(
                    "INSERT INTO runsentry_schema_migrations (version, checksum) VALUES (:version, :checksum)"
                ),
                {"version": path.name, "checksum": checksum},
            )
    await engine.dispose()


async def migrate_clickhouse(url: str, database: str, username: str, password: str) -> None:
    bootstrap = await clickhouse_connect.get_async_client(
        dsn=url, username=username, password=password
    )
    await bootstrap.command(f"CREATE DATABASE IF NOT EXISTS {database}")
    await bootstrap.close()
    client = await clickhouse_connect.get_async_client(
        dsn=url, database=database, username=username, password=password
    )
    await client.command(
        "CREATE TABLE IF NOT EXISTS runsentry_schema_migrations "
        "(version String, checksum FixedString(64), applied_at DateTime64(6, 'UTC') DEFAULT now64(6)) "
        "ENGINE = ReplacingMergeTree ORDER BY version"
    )
    migrations = Path(__file__).resolve().parents[4] / "deploy" / "clickhouse" / "migrations"
    for path in sorted(migrations.glob("*.sql")):
        body = path.read_text()
        checksum = hashlib.sha256(body.encode()).hexdigest()
        result = await client.query(
            "SELECT checksum FROM runsentry_schema_migrations "
            "WHERE version = {version:String} ORDER BY applied_at DESC LIMIT 1",
            parameters={"version": path.name},
        )
        current = result.result_rows[0][0] if result.result_rows else None
        if isinstance(current, bytes):
            current = current.decode().rstrip("\x00")
        if current:
            if current != checksum:
                raise RuntimeError(f"migration checksum changed: {path.name}")
            continue
        for statement in body.split("-- statement-break"):
            if statement.strip():
                await client.command(statement)
        await client.insert(
            "runsentry_schema_migrations",
            [[path.name, checksum]],
            column_names=["version", "checksum"],
        )
    await client.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--clickhouse-url", required=True)
    parser.add_argument("--clickhouse-database", default="runsentry")
    parser.add_argument("--clickhouse-user", default="runsentry")
    parser.add_argument("--clickhouse-password", required=True)
    args = parser.parse_args()

    async def run() -> None:
        await migrate_postgres(args.database_url)
        await migrate_clickhouse(
            args.clickhouse_url,
            args.clickhouse_database,
            args.clickhouse_user,
            args.clickhouse_password,
        )

    asyncio.run(run())


if __name__ == "__main__":
    main()
