from __future__ import annotations

from conftest import make_span
from runsentry_schema import ObjectReference, TextPart, ToolMetadata
from runsentry_storage import StoredObject
from runsentry_worker.content import externalize_oversized_content


class MemoryObjectStore:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    async def put_immutable(
        self, *, bucket: str, key: str, body: bytes, content_type: str, sha256: str
    ) -> StoredObject:
        self.objects[(bucket, key)] = body
        return StoredObject(
            reference=ObjectReference(
                bucket=bucket,
                key=key,
                content_type=content_type,
                size_bytes=len(body),
                sha256=sha256,
            ),
            created=True,
        )

    async def get(self, reference: ObjectReference) -> bytes:
        return self.objects[(reference.bucket, reference.key)]


async def test_externalizes_large_sanitized_content() -> None:
    large = "safe-" * 100
    span = make_span("large").model_copy(
        update={
            "input": (TextPart(text=large),),
            "attributes": {"input.value": large, "small": "kept"},
            "tool": ToolMetadata(name="calculator", arguments={"payload": large}),
        }
    )
    store = MemoryObjectStore()

    transformed = await externalize_oversized_content(
        span, store, bucket="content", threshold_bytes=64
    )

    assert transformed.input[0].type == "document_reference"
    assert transformed.attributes["small"] == "kept"
    assert "$runsentry_object_reference" in transformed.attributes["input.value"]
    assert transformed.tool is not None
    assert isinstance(transformed.tool.arguments, dict)
    assert "$runsentry_object_reference" in transformed.tool.arguments
    assert transformed.content_hashes
    assert len(transformed.object_references) == len(transformed.content_hashes)
    assert all(b"safe-" in body for body in store.objects.values())
