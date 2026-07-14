# ADR 0005: PostgreSQL durable queue

Status: accepted.

Use a jobs table with `FOR UPDATE SKIP LOCKED`, lease expiry, bounded retries, exponential backoff,
and dead-letter status. This avoids requiring Kafka for local installation while retaining a queue
protocol that can later support NATS JetStream or Kafka adapters.
