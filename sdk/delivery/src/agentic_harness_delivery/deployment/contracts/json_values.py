"""Strict immutable JSON values for approved lifecycle plans."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Any

type JsonScalar = str | int | float | bool | None
type FrozenJsonValue = JsonScalar | tuple["FrozenJsonValue", ...] | Mapping[str, "FrozenJsonValue"]


def freeze_json(value: Any, *, path: str = "metadata") -> FrozenJsonValue:
    """Validate JSON-only data and recursively freeze containers."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{path} contains a non-finite float")
        return value
    if isinstance(value, Mapping):
        frozen: dict[str, FrozenJsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"{path} object keys must be strings")
            frozen[key] = freeze_json(item, path=f"{path}.{key}")
        return MappingProxyType(frozen)
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return tuple(freeze_json(item, path=f"{path}[{index}]") for index, item in enumerate(value))
    raise TypeError(f"{path} contains non-JSON value {type(value).__name__}")


def thaw_json(value: FrozenJsonValue) -> JsonScalar | list[Any] | dict[str, Any]:
    """Return ordinary JSON containers for hashing and serialization."""
    if isinstance(value, Mapping):
        return {key: thaw_json(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [thaw_json(item) for item in value]
    return value


def freeze_json_object(
    value: Mapping[str, Any],
    *,
    path: str = "metadata",
) -> Mapping[str, FrozenJsonValue]:
    """Validate and freeze one JSON object."""
    frozen = freeze_json(value, path=path)
    if not isinstance(frozen, Mapping):
        raise TypeError(f"{path} must be a JSON object")
    return frozen
