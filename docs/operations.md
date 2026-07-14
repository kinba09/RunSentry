# Local operations

## Lifecycle

`make init` is idempotent and owns secret generation, migrations, and local bootstrap. `make up` starts the healthy stack. `make logs` follows application and Collector logs. `make down` stops services without deleting named volumes.

Readiness checks verify required dependencies; liveness checks only prove process responsiveness. The worker handles `SIGTERM`, stops claiming jobs, finishes its active operation, and closes clients. Collector retry and its sending queue isolate instrumented applications from canonicalizer, PostgreSQL, ClickHouse, and worker interruptions.

## Recovery

Canonicalization and evaluation jobs use PostgreSQL `FOR UPDATE SKIP LOCKED` leases. Expired leases are reclaimable. Failures use bounded exponential backoff; after the configured attempt limit, jobs remain in a debuggable `dead` state and the associated envelope/evaluation run is marked failed.

Raw objects are immutable and content-addressed, so a worker can safely retry after process death. ClickHouse reads collapse replacing-table versions immediately with `FINAL` or `argMax`, so duplicate delivery does not inflate the UI while background merges catch up.

## Ports

- Web: `127.0.0.1:3000`
- API: `127.0.0.1:8000`
- OTLP/gRPC: `127.0.0.1:4317`
- OTLP/HTTP: `127.0.0.1:4318`
- Optional Ollama: private Compose network only (`ollama:11434`)

PostgreSQL, ClickHouse, MinIO, canonicalizer, and worker ports are not published by default.
