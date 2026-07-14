# RunSentry roadmap

## Milestone 1 — production vertical slice

- Versioned canonical trace and evaluation contracts.
- OTLP HTTP/gRPC through an OpenTelemetry Collector.
- Redaction, immutable raw storage, durable normalization, and analytical storage.
- Session/trace reconstruction, overview dashboard, and trace explorer.
- Deterministic evaluators, one native judge, offline CLI, and example instrumentation.

## Milestone 2 — online evaluation and signals

- Policy-driven asynchronous sampling, coverage reporting, budgets, and structural detectors.
- Human annotation and release segmentation.

## Milestone 3 — intent and failure discovery

- Intent-card extraction, provider-neutral embeddings, cluster lifecycle/lineage, drift detection,
  failure signatures, and human review.

## Milestone 4 — production-to-eval and diagnosis

- Minimal reproducible regression-case generation with provenance and approval.
- Evidence-backed diagnosis with facts, inferences, hypotheses, validation, and abstention.

## Milestone 5 — reviewed improvements and hardening

- Artifact registry, isolated worktrees, minimal patches, validation, and draft pull requests.
- Go ingestion gateway, SDKs, RBAC, audit expansion, retention/deletion/export, HA, Helm, backup,
  air-gapped operation, and additional queue/storage adapters.

No milestone after Milestone 1 is represented by runtime stubs in the first release.
