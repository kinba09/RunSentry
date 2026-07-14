# System overview

RunSentry is a framework-neutral observability and evaluation system built around OpenTelemetry.

```text
instrumented application
  -> local/trusted OpenTelemetry Collector (OTLP HTTP or gRPC)
  -> authenticated canonicalizer (OTLP protobuf)
  -> sanitized immutable envelope in object storage + durable PostgreSQL job
  -> canonicalization worker and adapter registry
  -> ClickHouse canonical spans and summaries
  -> versioned API
  -> trace explorer, dashboards, and native evaluations
```

PostgreSQL owns identity, configuration, workflow, dataset, and job state. ClickHouse owns
high-volume analytical events and derived summaries. S3-compatible storage owns immutable OTLP
envelopes and large content. The stores are joined only by stable opaque identifiers.

The Collector is a trusted per-environment deployment and adds the environment-scoped ingestion
key when exporting to RunSentry. Tenant identity is resolved from that key, never from untrusted span
attributes. A future Go gateway can replace this ingress boundary without changing raw or canonical
contracts.

Core domain packages depend only on protocols and typed records. Framework mappings are adapters;
model vendors are providers; queue and persistence implementations sit at service boundaries.
