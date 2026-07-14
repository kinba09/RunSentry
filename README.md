# RunSentry

RunSentry is an open, framework-neutral observability and evaluation platform for AI agents. It accepts standard OTLP traces over gRPC or HTTP, removes sensitive content before durable persistence, normalizes framework-specific telemetry into a versioned schema, reconstructs traces in a real-data UI, and runs evidence-linked native evaluations.

This repository contains the first production vertical slice. It intentionally does not contain placeholders for the later online-evaluation, clustering, diagnosis, improvement, gateway, SDK, Helm, or HA phases; those boundaries are tracked in [ROADMAP.md](ROADMAP.md).

## Quick start

Prerequisites are Docker Desktop with Compose, `uv`, Node.js 24 LTS, Corepack, and GNU Make.

```bash
make init
make up
make demo
make eval
# optional evidence-linked local judge after the model is available
make eval-judge
```

`make init` creates `.env.local` with mode `0600`, runs both database migrations, creates the local owner/project/environment, and writes the ingestion key and bootstrap credentials once. Open [http://localhost:3000](http://localhost:3000) and use the credentials in `.env.local`.

The demo starts the optional local Ollama profile, makes real model and local-tool calls, and exports standard OpenTelemetry without importing a RunSentry SDK. Applications can export to either:

- OTLP/gRPC: `http://localhost:4317`
- OTLP/HTTP protobuf: `http://localhost:4318`

## System shape

```text
instrumented agent
  -> OpenTelemetry Collector (OTLP HTTP/gRPC, retry, queue, batch)
  -> canonicalizer (key resolution, bounded decode, redaction, immutable raw storage)
  -> PostgreSQL leased job
  -> worker (adapter selection, normalization, large-content externalization)
  -> ClickHouse canonical spans and summaries
  -> FastAPI + Next.js trace/evaluation UI
```

PostgreSQL owns tenant identity, authentication, configuration, durable work, datasets, evaluation runs, and audit history. ClickHouse owns canonical telemetry and evaluation result analytics. MinIO owns sanitized immutable OTLP envelopes and content-addressed oversized values. Tenant identity comes only from the hashed ingestion key—not span attributes.

See [system overview](docs/architecture/system-overview.md), [canonical schema](docs/canonical-schema.md), [privacy model](docs/privacy.md), and [operations guide](docs/operations.md).

## Development

```bash
make install          # uv workspace and frozen pnpm workspace
make lint             # Ruff, formatting, mypy, ESLint, TypeScript
make test             # unit and component tests
make test-integration # PostgreSQL/ClickHouse/MinIO/canonicalizer tests
make e2e              # Playwright against the real Compose stack
make eval-judge       # optional structured local task-completion judge
make generate-api     # OpenAPI JSON and generated web types
```

The Python workspace supports Python 3.12–3.14 and container builds use Python 3.13. Node is pinned to the Node 24 LTS line in the web image. Container references use immutable multi-architecture digests.

## Security and privacy defaults

- Ingestion keys use a high-entropy `rs_ing_<prefix>.<secret>` format and only SHA-256 hashes are stored.
- Passwords use Argon2id. Browser sessions are hashed server-side and sent in HTTP-only cookies; state-changing routes require CSRF tokens.
- The original payload hash is computed in memory. Redaction occurs before logging, PostgreSQL metadata, MinIO sanitized storage, queueing, or ClickHouse normalization.
- Unredacted persistence is disabled. Enabling it requires a non-default versioned privacy policy and has a separately bounded retention period.
- Oversized sanitized values are moved to immutable content-addressed MinIO objects and represented by canonical object references.
- Production configuration rejects insecure cookies and default object-store secrets.

Report vulnerabilities according to [SECURITY.md](SECURITY.md). RunSentry is licensed under [Apache-2.0](LICENSE).
