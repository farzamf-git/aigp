"""AIGP's versioned artifact encoding; this is deliberately not RFC 8785 JCS.

V1 sorts Python Unicode string keys, preserves array order, normalizes actual
sets, uses Python's finite JSON number serialization and emits UTF-8. Consumers
verify received artifact bytes; JavaScript JSON.stringify is not this encoder.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from datetime import datetime
from enum import Enum

CANONICALIZATION_VERSION = "aigp-json-v1"


def canonical_bytes(value: object) -> bytes:
    def normalize(item):
        if hasattr(item, "model_dump"):
            return normalize(item.model_dump(mode="json"))
        if isinstance(item, Mapping):
            if not all(isinstance(key, str) for key in item):
                raise ValueError("JSON object keys must be strings")
            return {key: normalize(child) for key, child in item.items()}
        if isinstance(item, (set, frozenset)):
            return sorted((normalize(child) for child in item), key=canonical_bytes)
        if isinstance(item, (tuple, list)):
            return [normalize(child) for child in item]
        if isinstance(item, datetime):
            if item.tzinfo is None:
                raise ValueError("Artifact timestamps must be timezone aware")
            return item.isoformat()
        if isinstance(item, Enum):
            return normalize(item.value)
        return item

    try:
        return json.dumps(
            normalize(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf-8", errors="strict")
    except (UnicodeError, OverflowError) as error:
        raise ValueError("JSON contains invalid Unicode or numeric values") from error


def content_digest(value: object) -> str:
    return "sha256:" + hashlib.sha256(canonical_bytes(value)).hexdigest()


def parse_finite_json(content: bytes, *, maximum_bytes: int = 512 * 1024, maximum_depth: int = 64):
    if len(content) > maximum_bytes:
        raise ValueError("JSON content exceeds the approved byte limit")

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate JSON object key")
            result[key] = value
        return result

    def reject_constant(_):
        raise ValueError("Non-finite JSON number")

    try:
        text = content.decode("utf-8", errors="strict")
        value = json.loads(text, object_pairs_hook=pairs, parse_constant=reject_constant)
    except (UnicodeError, RecursionError) as error:
        raise ValueError("JSON contains invalid Unicode or excessive nesting") from error

    def walk(item, depth):
        if depth > maximum_depth:
            raise ValueError("JSON content exceeds the approved nesting limit")
        if isinstance(item, float) and not math.isfinite(item):
            raise ValueError("Non-finite JSON number")
        if isinstance(item, str):
            try:
                item.encode("utf-8", errors="strict")
            except UnicodeError as error:
                raise ValueError("JSON contains invalid Unicode") from error
        elif isinstance(item, dict):
            for key, child in item.items():
                walk(key, depth + 1)
                walk(child, depth + 1)
        elif isinstance(item, list):
            for child in item:
                walk(child, depth + 1)

    walk(value, 0)
    return value
