"""Canonical, PII-safe HMAC cache key generation."""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import hmac
import json
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from pathlib import PurePath
from typing import Any
from uuid import UUID

from pydantic import BaseModel

from agentic_harness.execution.cache.contracts.models import CacheClass, CacheKey, CacheScope


def _json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def _canonical_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("non-finite floats cannot be cache key material")
        return {"$float": value.hex()}
    if isinstance(value, Decimal):
        return {"$decimal": str(value)}
    if isinstance(value, bytes):
        return {"$bytes_sha256": hashlib.sha256(value).hexdigest(), "$length": len(value)}
    if isinstance(value, (datetime, date)):
        return {"$datetime": value.isoformat()}
    if isinstance(value, UUID):
        return {"$uuid": str(value)}
    if isinstance(value, PurePath):
        return {"$path": value.as_posix()}
    if isinstance(value, Enum):
        return _canonical_value(value.value)
    if isinstance(value, BaseModel):
        return _canonical_value(value.model_dump(mode="python"))
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _canonical_value(dataclasses.asdict(value))
    if isinstance(value, Mapping):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("cache key mappings require string keys")
            normalized[key] = _canonical_value(item)
        return {key: normalized[key] for key in sorted(normalized)}
    if isinstance(value, (set, frozenset)):
        items = [_canonical_value(item) for item in value]
        return {"$set": sorted(items, key=_json_bytes)}
    if isinstance(value, (list, tuple)):
        return [_canonical_value(item) for item in value]
    raise TypeError(f"unsupported cache key material type: {type(value).__name__}")


def canonical_bytes(value: Any) -> bytes:
    """Return deterministic bytes.

    This function is public for deterministic testing and signatures. Do not
    log or persist its output because it can contain caller key material.
    """
    return _json_bytes(_canonical_value(value))


class CacheKeyFactory:
    """Build opaque HMAC-SHA256 keys with explicit domain separation."""

    def __init__(self, secret: bytes, *, key_version: str = "v1") -> None:
        if len(secret) < 32:
            raise ValueError("cache HMAC secret must contain at least 32 bytes")
        if not key_version:
            raise ValueError("key_version is required")
        self._secret = bytes(secret)
        self._key_version = key_version

    def digest_reference(self, kind: str, value: Any) -> str:
        """HMAC a reference without retaining its raw representation."""
        return self._digest({"domain": "reference", "kind": kind, "value": value})

    def build(
        self,
        *,
        cache_class: CacheClass,
        scope: CacheScope,
        material: Any,
    ) -> CacheKey:
        """Build an opaque key from scope and caller-defined equivalence data."""
        digest = self._digest(
            {
                "domain": "cache-key",
                "version": self._key_version,
                "class": cache_class.value,
                "scope": scope.key_material(),
                "material": material,
            }
        )
        return CacheKey(
            cache_class=cache_class,
            namespace=scope.namespace,
            digest=digest,
            key_version=self._key_version,
        )

    def _digest(self, value: Any) -> str:
        return hmac.new(self._secret, canonical_bytes(value), hashlib.sha256).hexdigest()


def stable_content_digest(value: bytes | str) -> str:
    """Return a non-secret content hash for already non-sensitive artifacts."""
    content = value if isinstance(value, bytes) else value.encode("utf-8")
    return hashlib.sha256(content).hexdigest()


def opaque_binary_reference(value: bytes) -> str:
    """Return a compact printable digest for an opaque binary artifact."""
    return base64.urlsafe_b64encode(hashlib.sha256(value).digest()).decode().rstrip("=")
