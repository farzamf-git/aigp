"""Deeply immutable value-object base for Evaluation contracts."""

from __future__ import annotations

from typing import Any

from pydantic import model_validator

from agentic_harness.shared.contracts import ImmutableSchema


class FrozenDict(dict):
    """JSON-compatible mapping that rejects every mutation operation."""

    def _immutable(self, *_args: Any, **_kwargs: Any) -> None:
        raise TypeError("evaluation contract mappings are immutable")

    __setitem__ = _immutable
    __delitem__ = _immutable
    clear = _immutable
    pop = _immutable
    popitem = _immutable
    setdefault = _immutable
    update = _immutable


def deep_freeze(value: Any) -> Any:
    """Recursively freeze mappings and sequences while preserving JSON output."""

    if isinstance(value, dict):
        frozen = dict.__new__(FrozenDict)
        dict.__init__(
            frozen,
            ((key, deep_freeze(item)) for key, item in value.items()),
        )
        return frozen
    if isinstance(value, list | tuple):
        return tuple(deep_freeze(item) for item in value)
    if isinstance(value, set | frozenset):
        return frozenset(deep_freeze(item) for item in value)
    return value


class DeepImmutableSchema(ImmutableSchema):
    """Frozen Pydantic model whose nested JSON containers are also immutable."""

    @model_validator(mode="after")
    def _freeze_nested_values(self) -> DeepImmutableSchema:
        for field_name in type(self).model_fields:
            value = getattr(self, field_name)
            frozen = deep_freeze(value)
            if frozen is not value:
                object.__setattr__(self, field_name, frozen)
        return self


__all__ = ["DeepImmutableSchema", "FrozenDict", "deep_freeze"]
