SHELL := /bin/bash
COMPOSE := docker compose --env-file .env.local

.PHONY: init install up down logs migrate bootstrap demo eval eval-judge test test-unit test-web test-integration e2e lint format web-install generate-api

init:
	./scripts/init-local.sh

install:
	uv sync --all-packages
	corepack pnpm install --frozen-lockfile

up:
	$(COMPOSE) build python-build web
	$(COMPOSE) up -d

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f api canonicalizer worker web otel-collector

migrate:
	$(COMPOSE) run --rm migrate

bootstrap:
	$(COMPOSE) run --rm --user "$$(id -u):$$(id -g)" cli bootstrap --write-env /state/.env.local

demo:
	$(COMPOSE) --profile judge up -d ollama
	$(COMPOSE) --profile judge run --rm ollama-pull
	$(COMPOSE) --profile judge run --rm demo-agent

eval:
	$(COMPOSE) run --rm cli eval run --case /state/examples/evals/demo.yaml --trace-id latest --wait

eval-judge:
	RUNSENTRY_JUDGE_MODEL=$${DEMO_MODEL:-qwen3:0.6b} $(COMPOSE) --profile judge up -d --force-recreate worker ollama
	$(COMPOSE) run --rm cli eval run --case /state/examples/evals/demo-judge.yaml --trace-id latest --wait

test: lint test-unit test-web

test-unit:
	uv run pytest -m "not integration and not e2e" --cov=packages --cov=apps --cov=services

test-web:
	corepack pnpm --filter @runsentry/web test

test-integration:
	$(COMPOSE) --profile test run --rm --build integration-tests

e2e:
	$(COMPOSE) --profile test run --rm --build e2e-tests

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy apps packages services
	corepack pnpm --filter @runsentry/web lint
	corepack pnpm --filter @runsentry/web typecheck

format:
	uv run ruff check --fix .
	uv run ruff format .
	corepack pnpm --filter @runsentry/web format

web-install:
	corepack pnpm install

generate-api:
	uv run python scripts/export-openapi.py
	corepack pnpm --filter @runsentry/web generate:api
