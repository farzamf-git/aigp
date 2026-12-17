"""Declarative environment-variable overrides for config objects.

Deployed processes need a handful of config values to come from the environment
(addresses known only post-deploy, secret ids, secure-posture toggles) without
editing code or YAML. Rather than hand-rolling ``if os.environ.get(...)`` blocks
per section, :func:`apply_env_overrides` takes a mapping of env var -> target and
applies each present one in place. Absent env vars leave the config untouched.

``env_bool`` is the shared truthy-string parser (``1/true/yes/on``) so every
boolean toggle is interpreted identically.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from typing import Any

from pydantic import BaseModel


def env_bool(name: str) -> bool | None:
    """Parse an env var as a bool, or ``None`` when unset.

    Truthy values: ``1``, ``true``, ``yes``, ``on`` (case-insensitive). Any other
    present value is ``False``; an unset var is ``None`` (leave the config as-is).
    """
    value = os.environ.get(name)
    if value is None:
        return None
    return value.strip().lower() in ("1", "true", "yes", "on")


def apply_env_overrides(
    target: Any,
    overrides: Mapping[str, str | tuple[str, Callable[[str], Any]]],
) -> None:
    """Apply present env vars onto ``target`` attributes in place.

    ``overrides`` maps an env-var name to either:

    - ``"attr_name"`` — set ``target.attr_name`` to the env var's string value
      when the var is set (and non-empty), or
    - ``("attr_name", caster)`` — set ``target.attr_name`` to ``caster(name)``
      when ``caster`` returns a non-``None`` value. Use ``env_bool`` (which reads
      the env var itself) as the caster for boolean toggles.

    Absent env vars (or casters returning ``None``) leave the attribute unchanged.
    Pydantic models are validated and updated atomically so interdependent
    deployment references cannot fail merely because one field is assigned
    before the rest of its required tuple.
    """
    updates: dict[str, Any] = {}
    for env_name, spec in overrides.items():
        if isinstance(spec, tuple):
            attr, caster = spec
            resolved = caster(env_name)
            if resolved is not None:
                updates[attr] = resolved
        else:
            raw = os.environ.get(env_name)
            if raw:
                updates[spec] = raw
    if not updates:
        return
    if isinstance(target, BaseModel):
        values = {
            field_name: getattr(target, field_name) for field_name in type(target).model_fields
        }
        validated = type(target).model_validate({**values, **updates})
        target.__dict__.update(validated.__dict__)
        target.__pydantic_fields_set__.update(validated.__pydantic_fields_set__)
        return
    for attr, value in updates.items():
        setattr(target, attr, value)
