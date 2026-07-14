from __future__ import annotations

import json

from runsentry_schema import GenericOtelAdapter, RawEnvelope


class LangGraphAdapter(GenericOtelAdapter):
    """Recognize LangGraph telemetry while retaining standard OTel normalization."""

    name = "langgraph"
    version = "1.0.0"

    def can_handle(self, envelope: RawEnvelope) -> float:
        if envelope.source_format != "otlp" or not envelope.payload:
            return 0.0
        serialized = json.dumps(envelope.payload, separators=(",", ":")).lower()
        markers = ("langgraph.", '"service.name":{"stringvalue":"langgraph')
        return 0.95 if any(marker in serialized for marker in markers) else 0.0


__all__ = ["LangGraphAdapter"]
