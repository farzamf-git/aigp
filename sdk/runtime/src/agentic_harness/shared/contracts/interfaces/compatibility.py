"""Compatibility analysis for versioned interface contracts."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Any

from pydantic import Field

from agentic_harness.shared.contracts.interfaces.definitions import InterfaceContract
from agentic_harness.shared.contracts.schema import ImmutableSchema


class CompatibilityLevel(StrEnum):
    """Compatibility result for a schema change."""

    COMPATIBLE = "compatible"
    BREAKING = "breaking"


class SchemaChange(ImmutableSchema):
    """One compatibility finding between two contract versions."""

    path: str = Field(min_length=1, max_length=1024)
    message: str = Field(min_length=1, max_length=2048)
    level: CompatibilityLevel


class CompatibilityReport(ImmutableSchema):
    """Machine-readable compatibility result for CI."""

    previous_ref: str
    current_ref: str
    changes: tuple[SchemaChange, ...] = ()

    @property
    def compatible(self) -> bool:
        """Return whether every detected change is compatible."""

        return all(change.level is CompatibilityLevel.COMPATIBLE for change in self.changes)


def compare_contracts(
    previous: InterfaceContract,
    current: InterfaceContract,
) -> CompatibilityReport:
    """Detect common backward-incompatible schema changes for CI."""

    if previous.contract_id != current.contract_id:
        raise ValueError("only versions of the same contract_id can be compared")
    changes = [
        *_compare_object_schema(previous.input_schema, current.input_schema, "input"),
        *_compare_object_schema(previous.output_schema, current.output_schema, "output"),
    ]
    old_errors = {error.code for error in previous.errors}
    new_errors = {error.code for error in current.errors}
    for removed in sorted(old_errors - new_errors):
        changes.append(
            SchemaChange(
                path=f"errors.{removed}",
                message="published error code was removed",
                level=CompatibilityLevel.BREAKING,
            )
        )
    return CompatibilityReport(
        previous_ref=previous.ref,
        current_ref=current.ref,
        changes=tuple(changes),
    )


def _compare_object_schema(
    previous: Mapping[str, Any],
    current: Mapping[str, Any],
    prefix: str,
) -> list[SchemaChange]:
    changes: list[SchemaChange] = []
    previous_properties = previous.get("properties", {})
    current_properties = current.get("properties", {})
    previous_required = set(previous.get("required", ()))
    current_required = set(current.get("required", ()))
    for removed in sorted(set(previous_properties) - set(current_properties)):
        changes.append(
            SchemaChange(
                path=f"{prefix}.{removed}",
                message="field was removed",
                level=CompatibilityLevel.BREAKING,
            )
        )
    for added in sorted(current_required - previous_required):
        if added not in previous_properties:
            changes.append(
                SchemaChange(
                    path=f"{prefix}.{added}",
                    message="new required field was added",
                    level=CompatibilityLevel.BREAKING,
                )
            )
    for name in sorted(set(previous_properties) & set(current_properties)):
        old = previous_properties[name]
        new = current_properties[name]
        if old.get("type") != new.get("type"):
            changes.append(
                SchemaChange(
                    path=f"{prefix}.{name}",
                    message="field type changed",
                    level=CompatibilityLevel.BREAKING,
                )
            )
        old_enum = set(old.get("enum", ()))
        new_enum = set(new.get("enum", ()))
        if old_enum and not old_enum.issubset(new_enum):
            changes.append(
                SchemaChange(
                    path=f"{prefix}.{name}",
                    message="accepted enum values were removed",
                    level=CompatibilityLevel.BREAKING,
                )
            )
    return changes


__all__ = [
    "CompatibilityLevel",
    "CompatibilityReport",
    "SchemaChange",
    "compare_contracts",
]
