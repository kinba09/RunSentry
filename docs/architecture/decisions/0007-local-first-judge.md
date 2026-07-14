# ADR 0007: Local-first model judge

Status: accepted.

The first judge uses the provider-neutral `ModelProvider` interface and a direct OpenAI-compatible
HTTP implementation. Its default documentation targets local Ollama; hosted compatible endpoints
work through configuration. Judge output is schema-validated and records prompt/model/config
versions, evidence, confidence, and abstention. Hidden reasoning is neither requested nor stored.
