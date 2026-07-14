# Optional LangGraph adapter

This package remains outside the RunSentry core workspace. It recognizes LangGraph-specific OTel markers and delegates normalization to the framework-neutral canonical adapter.

Install and run the optional example with:

```bash
uv run --project adapters/langgraph --extra example runsentry-langgraph-example
```

The example emits ordinary OTLP/HTTP telemetry to `http://localhost:4318/v1/traces` and imports no RunSentry SDK.
