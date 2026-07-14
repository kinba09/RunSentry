#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
umask 077

if [[ ! -f .env.local ]]; then
  postgres_password="$(openssl rand -hex 24)"
  clickhouse_password="$(openssl rand -hex 24)"
  minio_password="$(openssl rand -hex 24)"
  admin_password="$(openssl rand -base64 24 | tr -d '\n')"
  temporary=".env.local.tmp"
  {
    echo "POSTGRES_DB=runsentry"
    echo "POSTGRES_USER=runsentry"
    echo "POSTGRES_PASSWORD=${postgres_password}"
    echo "CLICKHOUSE_DB=runsentry"
    echo "CLICKHOUSE_USER=runsentry"
    echo "CLICKHOUSE_PASSWORD=${clickhouse_password}"
    echo "MINIO_ROOT_USER=runsentry"
    echo "MINIO_ROOT_PASSWORD=${minio_password}"
    echo "RUNSENTRY_DATABASE_URL=postgresql+asyncpg://runsentry:${postgres_password}@postgres:5432/runsentry"
    echo "RUNSENTRY_CLICKHOUSE_URL=http://clickhouse:8123"
    echo "RUNSENTRY_CLICKHOUSE_DATABASE=runsentry"
    echo "RUNSENTRY_CLICKHOUSE_USER=runsentry"
    echo "RUNSENTRY_CLICKHOUSE_PASSWORD=${clickhouse_password}"
    echo "RUNSENTRY_S3_ENDPOINT_URL=http://minio:9000"
    echo "RUNSENTRY_S3_ACCESS_KEY=runsentry"
    echo "RUNSENTRY_S3_SECRET_KEY=${minio_password}"
    echo "RUNSENTRY_ADMIN_EMAIL=admin@localhost"
    echo "RUNSENTRY_ADMIN_PASSWORD=${admin_password}"
    echo "RUNSENTRY_API_URL=http://api:8000"
    echo "NEXT_PUBLIC_RUNSENTRY_API_URL="
    echo "RUNSENTRY_API_HOST_PORT=8000"
    echo "RUNSENTRY_WEB_HOST_PORT=3000"
    echo "RUNSENTRY_BOOTSTRAP_ORG=local"
    echo "RUNSENTRY_BOOTSTRAP_PROJECT=runsentry-demo"
    echo "RUNSENTRY_BOOTSTRAP_ENVIRONMENT=development"
  } > "${temporary}"
  chmod 600 "${temporary}"
  mv "${temporary}" .env.local
  echo "Created .env.local with mode 0600."
fi

docker compose --env-file .env.local up -d postgres clickhouse minio
docker compose --env-file .env.local build python-build
docker compose --env-file .env.local run --rm migrate
docker compose --env-file .env.local run --rm --no-deps \
  --user "$(id -u):$(id -g)" cli bootstrap --write-env /state/.env.local

echo "RunSentry local state initialized. Run 'make up' next."
