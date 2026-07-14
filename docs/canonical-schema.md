# Canonical schema 1.0.0

The `runsentry-schema` package is the compatibility boundary between ingestion sources and every RunSentry consumer. A stored span records both its source format/version and canonical version.

## Invariants

- All span timestamps are timezone-aware UTC values; durations are non-negative integer nanoseconds and must match the timestamp interval.
- Monetary values use decimal representation plus an ISO-style three-letter currency. RunSentry displays supplied values and does not silently infer prices.
- Attribute values are recursive JSON. Unknown source and resource attributes remain available to consumers.
- Content is a discriminated union: text, JSON, tool call/result, citation, and image/audio/document/binary object references.
- `event_id` is stable for the same project, trace, span, and source start time. `ingest_version` orders later source observations so ClickHouse retries are logically idempotent.
- Missing session IDs fall back to the trace ID. Missing parents remain explicit `parent_span_id` values and reconstruct as visible orphan roots.
- Unknown operation semantics become `custom`; core code never guesses domain-specific tool behavior.
- Organization, project, environment, and release identity are injected from trusted ingestion context. Adapters never accept tenant identity from telemetry attributes.

## Operation taxonomy

`agent.invoke`, `workflow.invoke`, `model.generate`, `model.embed`, `tool.execute`, `retrieval.query`, `retrieval.rerank`, `memory.read`, `memory.write`, `guardrail.check`, `human.input`, `agent.handoff`, and `custom`.

## Adapter selection

Adapters implement `can_handle(envelope) -> confidence` and `normalize(envelope, context)`. The highest positive confidence wins. OpenInference receives higher confidence when its span-kind attributes are present; generic OTel remains the fallback. The optional LangGraph adapter lives outside core and is installed only by consumers that need it.

Schema changes follow [ADR 0002](architecture/decisions/0002-schema-versioning.md). Additive fields remain within a compatible line; semantic or validation-breaking changes require a new canonical version and explicit migration/reader support.
