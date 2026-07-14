# ADR 0001: Monorepo and runtimes

Status: accepted.

Use a single repository with a uv Python workspace and pnpm frontend workspace. Python implements
the control plane, schemas, evaluation, and first normalization workers. TypeScript/Next.js
implements the UI. The high-throughput Go gateway is deferred until the canonical boundary is
proven. This minimizes protocol duplication while keeping package boundaries enforceable.
