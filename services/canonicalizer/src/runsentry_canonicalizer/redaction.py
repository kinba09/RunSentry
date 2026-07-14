from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from typing import Any

from runsentry_config import ContentCaptureMode, RedactionPolicy


@dataclass(frozen=True)
class RedactionOutcome:
    payload: dict[str, Any]
    detection_types: tuple[str, ...]
    replacements: int


BUILTIN_PATTERNS: tuple[tuple[str, str], ...] = (
    ("email", r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b"),
    ("phone", r"(?<!\d)(?:\+?1[-.\s]?)?(?:\(?\d{3}\)?[-.\s]?)\d{3}[-.\s]?\d{4}(?!\d)"),
    ("credit_card", r"(?<!\d)(?:\d[ -]*?){13,19}(?!\d)"),
    ("national_id", r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)"),
    ("jwt", r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
    ("api_key", r"(?i)\b(?:sk|api|token|key)[-_][A-Za-z0-9_-]{16,}\b"),
    ("database_url", r"(?i)\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis)://[^\s]+"),
    (
        "private_key",
        r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----[\s\S]*?-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
    ),
    (
        "ip_address",
        r"(?<!\d)(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?!\d)",
    ),
)

CONTENT_KEYS = (
    "input",
    "output",
    "prompt",
    "completion",
    "message",
    "tool.arguments",
    "tool.result",
    "retrieval.documents",
)

PROTOBUF_NUMERIC_STRING_FIELDS = {
    "startTimeUnixNano",
    "endTimeUnixNano",
    "timeUnixNano",
    "observedTimeUnixNano",
}


class Redactor:
    def __init__(self, policy: RedactionPolicy, capture_mode: ContentCaptureMode) -> None:
        self._policy = policy
        self._capture_mode = capture_mode
        patterns = list(BUILTIN_PATTERNS)
        patterns.extend(
            (f"custom_{index + 1}", pattern) for index, pattern in enumerate(policy.custom_patterns)
        )
        self._patterns = tuple((name, re.compile(pattern)) for name, pattern in patterns)

    def redact(self, payload: dict[str, Any]) -> RedactionOutcome:
        found: set[str] = set()
        counter = [0]
        sanitized = self._walk(copy.deepcopy(payload), found, counter)
        return RedactionOutcome(
            payload=sanitized,
            detection_types=tuple(sorted(found)),
            replacements=counter[0],
        )

    def _walk(
        self,
        node: Any,
        found: set[str],
        counter: list[int],
        field_name: str | None = None,
        attribute_key: str | None = None,
    ) -> Any:
        if isinstance(node, list):
            return [self._walk(item, found, counter, field_name, attribute_key) for item in node]
        if isinstance(node, dict):
            if "key" in node and "value" in node and isinstance(node["key"], str):
                key = node["key"]
                if self._should_remove_attribute(key):
                    kind = "content_capture" if self._is_content_key(key) else "attribute_policy"
                    found.add(kind)
                    counter[0] += 1
                    node["value"] = {"stringValue": self._replacement(kind)}
                    return node
            if "intValue" in node and isinstance(node["intValue"], str):
                if not attribute_key or not attribute_key.lower().endswith("time_unix_nano"):
                    redacted = self._redact_text(node["intValue"], found, counter)
                    if redacted != node["intValue"]:
                        return {"stringValue": redacted}
            otel_attribute_key = (
                node["key"]
                if "key" in node and "value" in node and isinstance(node["key"], str)
                else attribute_key
            )
            return {
                key: self._walk(
                    value,
                    found,
                    counter,
                    key,
                    otel_attribute_key if key == "value" else attribute_key,
                )
                for key, value in node.items()
            }
        if isinstance(node, str):
            if field_name in PROTOBUF_NUMERIC_STRING_FIELDS:
                return node
            if (
                field_name == "intValue"
                and attribute_key
                and attribute_key.lower().endswith("time_unix_nano")
            ):
                return node
            return self._redact_text(node, found, counter)
        return node

    def _redact_text(self, text: str, found: set[str], counter: list[int]) -> str:
        result = text
        for kind, pattern in self._patterns:
            result, count = pattern.subn(self._replacement(kind), result)
            if count:
                found.add(kind)
                counter[0] += count
        return result

    def _should_remove_attribute(self, key: str) -> bool:
        lowered = key.lower()
        if lowered in {item.lower() for item in self._policy.attribute_denylist}:
            return True
        if self._policy.attribute_allowlist and lowered not in {
            item.lower() for item in self._policy.attribute_allowlist
        }:
            return True
        return self._capture_mode is ContentCaptureMode.NONE and self._is_content_key(lowered)

    @staticmethod
    def _is_content_key(key: str) -> bool:
        lowered = key.lower()
        return any(fragment in lowered for fragment in CONTENT_KEYS)

    def _replacement(self, kind: str) -> str:
        return self._policy.replacement.format(type=kind)
