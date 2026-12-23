"""Copy audit entries to S3 as they happen."""

from __future__ import annotations

import json
import uuid
from typing import Any


class S3AuditSink:
    """Write one object per entry. With Object Lock on the bucket, nobody can change it later.

    `client` is boto3.client("s3"). Each process gets its own folder, so replicas never collide.
    """

    def __init__(self, client: Any, bucket: str) -> None:
        self._client = client
        self._bucket = bucket
        self._folder = uuid.uuid4().hex

    def __call__(self, number: int, entry: dict[str, Any]) -> None:
        self._client.put_object(
            Bucket=self._bucket,
            Key=f"audit/{self._folder}/{number:08d}.json",
            Body=json.dumps(entry, sort_keys=True).encode(),
            ContentType="application/json",
            ChecksumAlgorithm="SHA256",
            IfNoneMatch="*",  # Refuse to overwrite.
        )
