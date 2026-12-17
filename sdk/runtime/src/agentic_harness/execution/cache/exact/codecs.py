"""Safe built-in cache codecs."""

from __future__ import annotations

import base64
import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel


def _json_default(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, bytes):
        return {"__agentic_cache_type__": "bytes", "value": base64.b64encode(value).decode()}
    if isinstance(value, datetime):
        return {"__agentic_cache_type__": "datetime", "value": value.isoformat()}
    if isinstance(value, date):
        return {"__agentic_cache_type__": "date", "value": value.isoformat()}
    if isinstance(value, Decimal):
        return {"__agentic_cache_type__": "decimal", "value": str(value)}
    if isinstance(value, (set, frozenset)):
        return {"__agentic_cache_type__": "set", "value": sorted(value, key=repr)}
    raise TypeError(f"value of type {type(value).__name__} is not JSON cache serializable")


def _json_object_hook(value: dict[str, Any]) -> Any:
    kind = value.get("__agentic_cache_type__")
    raw = value.get("value")
    if kind == "bytes" and isinstance(raw, str):
        return base64.b64decode(raw)
    if kind == "datetime" and isinstance(raw, str):
        return datetime.fromisoformat(raw)
    if kind == "date" and isinstance(raw, str):
        return date.fromisoformat(raw)
    if kind == "decimal" and isinstance(raw, str):
        return Decimal(raw)
    if kind == "set" and isinstance(raw, list):
        return set(raw)
    return value


class JsonCacheCodec:
    """Deterministic JSON codec with a small safe extended-type vocabulary."""

    content_type = "application/json"

    def encode(self, value: Any) -> bytes:
        return json.dumps(
            value,
            default=_json_default,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")

    def decode(self, payload: bytes) -> Any:
        return json.loads(payload.decode("utf-8"), object_hook=_json_object_hook)
