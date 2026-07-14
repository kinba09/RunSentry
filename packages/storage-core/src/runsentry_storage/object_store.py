from __future__ import annotations

import hashlib
from typing import Any, cast

import aioboto3
from botocore.exceptions import ClientError
from runsentry_schema import ObjectReference

from runsentry_storage.contracts import StoredObject


class S3ObjectStore:
    def __init__(
        self,
        *,
        endpoint_url: str,
        access_key: str,
        secret_key: str,
        region: str = "us-east-1",
    ) -> None:
        self._endpoint_url = endpoint_url
        self._access_key = access_key
        self._secret_key = secret_key
        self._region = region
        self._session = aioboto3.Session()

    def _client(self) -> Any:
        return self._session.client(
            "s3",
            endpoint_url=self._endpoint_url,
            aws_access_key_id=self._access_key,
            aws_secret_access_key=self._secret_key,
            region_name=self._region,
        )

    async def ensure_bucket(self, bucket: str) -> None:
        async with self._client() as client:
            try:
                await client.head_bucket(Bucket=bucket)
            except ClientError as exc:
                code = str(exc.response.get("Error", {}).get("Code", ""))
                if code not in {"404", "NoSuchBucket", "NotFound"}:
                    raise
                await client.create_bucket(Bucket=bucket)

    async def bucket_exists(self, bucket: str) -> bool:
        async with self._client() as client:
            try:
                await client.head_bucket(Bucket=bucket)
                return True
            except ClientError:
                return False

    async def put_immutable(
        self, *, bucket: str, key: str, body: bytes, content_type: str, sha256: str
    ) -> StoredObject:
        actual = hashlib.sha256(body).hexdigest()
        if actual != sha256:
            raise ValueError("object hash does not match body")
        created = True
        async with self._client() as client:
            try:
                existing = await client.head_object(Bucket=bucket, Key=key)
                if existing.get("Metadata", {}).get("sha256") != sha256:
                    raise RuntimeError("immutable object key already contains different content")
                created = False
            except ClientError as exc:
                code = str(exc.response.get("Error", {}).get("Code", ""))
                if code not in {"404", "NoSuchKey", "NotFound"}:
                    raise
                await client.put_object(
                    Bucket=bucket,
                    Key=key,
                    Body=body,
                    ContentType=content_type,
                    Metadata={"sha256": sha256},
                )
        return StoredObject(
            reference=ObjectReference(
                bucket=bucket,
                key=key,
                content_type=content_type,
                size_bytes=len(body),
                sha256=sha256,
            ),
            created=created,
        )

    async def get(self, reference: ObjectReference) -> bytes:
        async with self._client() as client:
            response = await client.get_object(Bucket=reference.bucket, Key=reference.key)
            body = await response["Body"].read()
        if hashlib.sha256(body).hexdigest() != reference.sha256:
            raise RuntimeError("stored object failed integrity verification")
        return cast(bytes, body)
