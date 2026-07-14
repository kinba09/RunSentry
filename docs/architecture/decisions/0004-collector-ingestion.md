# ADR 0004: Collector ingestion

Status: accepted.

The first release uses the upstream OpenTelemetry Collector for public OTLP HTTP/gRPC. A trusted
collector forwards standard protobuf to the Python canonicalizer with an environment-scoped key.
This keeps applications independent of a RunSentry SDK and leaves a stable boundary for the future
Go gateway.
