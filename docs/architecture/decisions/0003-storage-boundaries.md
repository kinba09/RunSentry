# ADR 0003: Storage boundaries

Status: accepted.

PostgreSQL stores control-plane state and durable jobs, ClickHouse stores analytical records, and
MinIO stores immutable envelopes and large content. Cross-store writes are coordinated through a
PostgreSQL job and stable event identifiers rather than distributed transactions. ClickHouse tables
use replacing/version semantics so worker retries remain logically idempotent.
