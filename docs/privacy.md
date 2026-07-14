# Privacy and content handling

The canonicalizer computes the original decoded OTLP payload hash in memory, performs structured and regex redaction, rebuilds protobuf from the sanitized document, and only then performs default persistence. Logs contain identifiers, sizes, result categories, and replacement counts—not payload content or credentials.

The default `sanitized` capture mode retains sanitized input/output. `none` replaces content-bearing attributes while retaining trace structure. `full` does not bypass redaction; it retains all fields that survive the versioned policy. Built-in detectors cover email, phone, payment-card-like values, national identifiers, JWTs, API keys, database URLs, private keys, and IP addresses. Operators can configure deny/allow lists and custom patterns.

Sanitized raw envelopes carry original and sanitized SHA-256 values, policy version, detection categories, replacement count, privacy-policy version, and retention deadline. Large sanitized canonical values are content-addressed in the content bucket and replaced with typed references.

`RUNSENTRY_RETAIN_UNREDACTED_RAW=true` is rejected unless `RUNSENTRY_PRIVACY_POLICY_VERSION` is changed from `default-deny-1`. When explicitly approved, originals use a separate bucket and a separate retention deadline capped at 30 days. Production operators are responsible for MinIO lifecycle rules that enforce the recorded deadlines; database metadata makes retention auditable.
