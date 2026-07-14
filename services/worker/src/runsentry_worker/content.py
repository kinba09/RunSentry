from __future__ import annotations

import hashlib
import json
from typing import cast

from runsentry_schema import CanonicalSpan, ContentPart, DocumentPart, ObjectReference
from runsentry_schema.models import JSONValue
from runsentry_storage import ObjectStore


async def externalize_oversized_content(
    span: CanonicalSpan,
    object_store: ObjectStore,
    *,
    bucket: str,
    threshold_bytes: int,
) -> CanonicalSpan:
    """Replace large canonical values with immutable, content-addressed references."""
    references: dict[str, ObjectReference] = {
        reference.sha256: reference for reference in span.object_references
    }

    async def store(body: bytes, content_type: str) -> ObjectReference:
        digest = hashlib.sha256(body).hexdigest()
        suffix = "txt" if content_type == "text/plain" else "json"
        stored = await object_store.put_immutable(
            bucket=bucket,
            key=(
                f"content/{span.organization_id}/{span.project_id}/{digest[:2]}/{digest}.{suffix}"
            ),
            body=body,
            content_type=content_type,
            sha256=digest,
        )
        references[digest] = stored.reference
        return stored.reference

    async def value(value: JSONValue) -> JSONValue:
        if isinstance(value, str):
            body = value.encode()
            content_type = "text/plain"
        else:
            body = json.dumps(
                value, ensure_ascii=False, separators=(",", ":"), sort_keys=True
            ).encode()
            content_type = "application/json"
        if len(body) <= threshold_bytes:
            return value
        reference = await store(body, content_type)
        return cast(
            JSONValue,
            {"$runsentry_object_reference": reference.model_dump(mode="json")},
        )

    async def parts(items: tuple[ContentPart, ...]) -> tuple[ContentPart, ...]:
        transformed: list[ContentPart] = []
        for part in items:
            body = part.model_dump_json().encode()
            if len(body) <= threshold_bytes:
                transformed.append(part)
                continue
            reference = await store(body, "application/json")
            transformed.append(
                DocumentPart(reference=reference, title=f"Externalized {part.type} content")
            )
        return tuple(transformed)

    attributes = {key: await value(item) for key, item in span.attributes.items()}
    resource_attributes = {key: await value(item) for key, item in span.resource_attributes.items()}
    tool = span.tool
    if tool is not None:
        tool = tool.model_copy(
            update={
                "arguments": await value(tool.arguments),
                "result": await value(tool.result),
            }
        )
    input_parts = await parts(span.input)
    output_parts = await parts(span.output)
    ordered_references = tuple(sorted(references.values(), key=lambda item: item.sha256))
    return span.model_copy(
        update={
            "input": input_parts,
            "output": output_parts,
            "attributes": attributes,
            "resource_attributes": resource_attributes,
            "tool": tool,
            "content_hashes": tuple(reference.sha256 for reference in ordered_references),
            "object_references": ordered_references,
        }
    )
