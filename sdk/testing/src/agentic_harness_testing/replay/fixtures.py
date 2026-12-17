"""Strict in-memory loading for sanitized lifecycle replay fixtures."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentic_harness_testing.replay.models import (
    LifecycleObservation,
    LifecycleOperation,
    LifecycleReplayFixture,
    ObservationDisposition,
)

_FIXTURE_FIELDS = frozenset(
    {
        "fixture_id",
        "resource_kind",
        "operation",
        "timeout_seconds",
        "observations",
    }
)
_OBSERVATION_FIELDS = frozenset({"at_seconds", "state", "disposition", "reason_code"})


def load_fixture(
    value: LifecycleReplayFixture | Mapping[str, Any],
) -> LifecycleReplayFixture:
    """Load one fixture from an in-memory object with no provider payload escape hatch."""

    if isinstance(value, LifecycleReplayFixture):
        return value
    if not isinstance(value, Mapping):
        raise TypeError("fixture must be a LifecycleReplayFixture or mapping")
    _reject_unknown(value, allowed=_FIXTURE_FIELDS, subject="fixture")

    raw_observations = value.get("observations")
    if not isinstance(raw_observations, (list, tuple)):
        raise TypeError("fixture observations must be an in-memory list or tuple")

    observations: list[LifecycleObservation] = []
    for index, item in enumerate(raw_observations):
        if not isinstance(item, Mapping):
            raise TypeError(f"observation {index} must be a mapping")
        _reject_unknown(item, allowed=_OBSERVATION_FIELDS, subject=f"observation {index}")
        observations.append(
            LifecycleObservation(
                at_seconds=_number(item.get("at_seconds"), field=f"observation {index} offset"),
                state=_string(item.get("state"), field=f"observation {index} state"),
                disposition=ObservationDisposition(
                    _string(
                        item.get("disposition"),
                        field=f"observation {index} disposition",
                    )
                ),
                reason_code=_optional_string(
                    item.get("reason_code"),
                    field=f"observation {index} reason_code",
                ),
            )
        )

    return LifecycleReplayFixture(
        fixture_id=_string(value.get("fixture_id"), field="fixture_id"),
        resource_kind=_string(value.get("resource_kind"), field="resource_kind"),
        operation=LifecycleOperation(_string(value.get("operation"), field="operation")),
        timeout_seconds=_number(value.get("timeout_seconds"), field="timeout_seconds"),
        observations=tuple(observations),
    )


def _reject_unknown(
    value: Mapping[str, Any],
    *,
    allowed: frozenset[str],
    subject: str,
) -> None:
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise ValueError(f"{subject} contains unsupported fields: {', '.join(unknown)}")


def _string(value: Any, *, field: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field} must be a string")
    return value


def _optional_string(value: Any, *, field: str) -> str | None:
    if value is None:
        return None
    return _string(value, field=field)


def _number(value: Any, *, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{field} must be a number")
    return float(value)
