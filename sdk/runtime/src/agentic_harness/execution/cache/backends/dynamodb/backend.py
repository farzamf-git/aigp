"""Lazy DynamoDB exact-cache backend."""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from agentic_harness.execution.cache.contracts.models import (
    CacheClass,
    CacheEntry,
    CacheKey,
    utc_now,
)


class DynamoDBCacheBackend:
    """DynamoDB backend using native Python types through the resource API.

    ``expires_at`` is both checked synchronously on every read and written as an
    epoch-seconds DynamoDB TTL attribute. DynamoDB TTL deletion is asynchronous
    and is never used as the freshness boundary.
    """

    name = "dynamodb"

    def __init__(
        self,
        table_name: str,
        *,
        region_name: str | None = None,
        endpoint_url: str | None = None,
        consistent_read: bool = False,
        table: Any | None = None,
        resource_factory: Callable[[], Any] | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        if not table_name:
            raise ValueError("table_name is required")
        self._table_name = table_name
        self._region_name = region_name
        self._endpoint_url = endpoint_url
        self._consistent_read = consistent_read
        self._table_instance = table
        self._resource_factory = resource_factory
        self._clock = clock
        self._lock = threading.Lock()

    def get(self, key: CacheKey) -> CacheEntry | None:
        response = self._table().get_item(
            Key={"pk": key.storage_key},
            ConsistentRead=self._consistent_read,
        )
        item = response.get("Item")
        if item is None:
            return None
        expires_at = datetime.fromtimestamp(int(item["expires_at"]), tz=UTC)
        if self._clock() >= expires_at:
            with contextlib.suppress(Exception):
                self._table().delete_item(Key={"pk": key.storage_key})
            return None
        stored_key = CacheKey(
            cache_class=CacheClass(item["cache_class"]),
            namespace=item["namespace"],
            digest=item["digest"],
            key_version=item["key_version"],
        )
        if stored_key != key:
            return None
        return CacheEntry(
            key=stored_key,
            payload=bytes(item["payload"]),
            created_at=datetime.fromtimestamp(int(item["created_at"]), tz=UTC),
            expires_at=expires_at,
            content_type=item["content_type"],
            metadata=dict(item.get("metadata", {})),
        )

    def put(self, entry: CacheEntry) -> None:
        if entry.is_expired(self._clock()):
            return
        self._table().put_item(
            Item={
                "pk": entry.key.storage_key,
                "cache_class": entry.key.cache_class.value,
                "namespace": entry.key.namespace,
                "digest": entry.key.digest,
                "key_version": entry.key.key_version,
                "payload": entry.payload,
                "content_type": entry.content_type,
                "metadata": dict(entry.metadata),
                "created_at": int(entry.created_at.timestamp()),
                "expires_at": int(entry.expires_at.timestamp()),
            }
        )

    def delete(self, key: CacheKey) -> bool:
        response = self._table().delete_item(
            Key={"pk": key.storage_key},
            ReturnValues="ALL_OLD",
        )
        return "Attributes" in response

    def _table(self) -> Any:
        if self._table_instance is not None:
            return self._table_instance
        with self._lock:
            if self._table_instance is None:
                resource = self._resource_factory() if self._resource_factory else self._resource()
                self._table_instance = resource.Table(self._table_name)
        return self._table_instance

    def _resource(self) -> Any:
        import boto3

        return boto3.resource(
            "dynamodb",
            region_name=self._region_name,
            endpoint_url=self._endpoint_url,
        )
