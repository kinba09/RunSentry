# ADR 0002: Canonical schema versioning

Status: accepted.

The canonical schema begins at `1.0.0` and follows semantic versioning. Additive optional fields are
minor changes; removals or semantic changes are major changes. Every raw envelope records source
format/version and every canonical record records canonical version. Unknown operations become
`custom`, unknown attributes are preserved, and generated JSON Schema plus contract tests prevent
unintentional incompatibility.
