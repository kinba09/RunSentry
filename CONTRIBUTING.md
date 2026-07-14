# Contributing to RunSentry

RunSentry uses Python 3.12–3.14, uv, Node.js 24, pnpm, and Docker Compose.

1. Run `make init` and `make install`.
2. Make a small, typed change with tests.
3. Run `make test`; use `make test-integration` for storage or ingestion changes.
4. Update architecture or schema documentation when contracts change.

Do not introduce framework dependencies into core packages, duplicate canonical schemas, log
sensitive content, or merge unfinished behavior behind claims that it is complete.
