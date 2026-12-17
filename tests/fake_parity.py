"""F9.1: a fake must expose the same public surface as the real implementation it stands in for."""

from __future__ import annotations

import inspect


def _public(cls: type) -> dict[str, object]:
    names = {name for name in dir(cls) if not name.startswith("_")}
    names |= set(getattr(cls, "__dataclass_fields__", {}))
    names |= set(getattr(cls, "__annotations__", {}))
    return {name: inspect.getattr_static(cls, name, None) for name in names if not name.startswith("_")}


def _parameters(member: object) -> list[str] | None:
    function = member.__func__ if isinstance(member, (staticmethod, classmethod)) else member
    if not callable(function) or isinstance(function, type):
        return None
    return [
        name
        for name, parameter in inspect.signature(function).parameters.items()
        if name not in {"self", "cls"} and parameter.kind is not parameter.VAR_KEYWORD
    ]


def parity_gaps(fake: type, real: type) -> list[str]:
    """Public names the fake lacks, and methods whose parameter names differ."""
    fake_members, real_members = _public(fake), _public(real)
    gaps = [f"{fake.__name__} lacks {name}" for name in sorted(set(real_members) - set(fake_members))]
    for name in sorted(set(real_members) & set(fake_members)):
        expected, actual = _parameters(real_members[name]), _parameters(fake_members[name])
        if expected is not None and actual != expected:
            gaps.append(f"{fake.__name__}.{name}{actual} differs from {real.__name__}.{name}{expected}")
    return gaps
