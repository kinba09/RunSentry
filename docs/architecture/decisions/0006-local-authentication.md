# ADR 0006: Secure local authentication

Status: accepted.

Bootstrap creates one local owner and tenant-scoped ingestion key. Passwords use Argon2id;
high-entropy API keys are stored only as hashes and compared in constant time. The browser uses
HTTP-only same-site sessions and CSRF protection for state changes. Full RBAC administration is
deferred, but all records and queries are tenant-scoped from the first migration.
