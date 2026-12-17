"""In-process provider for provider-neutral catalog records."""

from __future__ import annotations

from typing import Any

from agentic_harness.control_plane.registry.core.records import RegistryRecord, RegistryRecordKind
from agentic_harness.control_plane.registry.integrations.observability import (
    RegistryTelemetryHook,
    emit_target,
)
from agentic_harness.shared.contracts import SafeReference


class Registry:
    """An in-process catalog constructed during application composition."""

    def __init__(
        self,
        records: list[RegistryRecord] | None = None,
        *,
        telemetry_hook: RegistryTelemetryHook | None = None,
    ) -> None:
        self._records: dict[tuple[str, str], RegistryRecord] = {}
        self._telemetry_hook = telemetry_hook
        for record in records or ():
            self.register(record)

    def register(
        self,
        record: RegistryRecord,
        *,
        replace: bool = True,
        references: tuple[SafeReference, ...] = (),
    ) -> RegistryRecord:
        """Add or replace one catalog record."""

        if not replace and record.key in self._records:
            raise KeyError(f"registry already has {record.kind}:{record.name}")
        replaced = record.key in self._records
        self._records[record.key] = record
        emit_target(
            self._telemetry_hook,
            "registry.target.described",
            target_kind=str(record.kind),
            target_name=record.name,
            source="catalog",
            outcome="replaced" if replaced else "registered",
            version=record.version,
            identity_required=record.identity is not None,
            contracts_required=record.contracts is not None
            and record.contracts.validation_required,
            telemetry_required=record.telemetry is not None
            and record.telemetry.target_evidence_required,
            audit_required=record.audit is not None and record.audit.decision_evidence_required,
            references=references,
        )
        return record

    def get(
        self,
        kind: RegistryRecordKind | str,
        name: str,
        *,
        references: tuple[SafeReference, ...] = (),
    ) -> RegistryRecord | None:
        """Return the record for ``(kind, name)`` or ``None``."""

        record = self._records.get((str(kind), name))
        emit_target(
            self._telemetry_hook,
            "registry.target.lookup",
            target_kind=str(kind),
            target_name=name,
            source="catalog",
            outcome="resolved" if record is not None else "not_found",
            version=record.version if record is not None else None,
            identity_required=record is not None and record.identity is not None,
            contracts_required=record is not None
            and record.contracts is not None
            and record.contracts.validation_required,
            telemetry_required=record is not None
            and record.telemetry is not None
            and record.telemetry.target_evidence_required,
            audit_required=record is not None
            and record.audit is not None
            and record.audit.decision_evidence_required,
            reason_code=None if record is not None else "target_not_found",
            references=references,
        )
        return record

    def list(self, kind: RegistryRecordKind | str | None = None) -> list[RegistryRecord]:
        """List records, optionally filtered to one kind."""

        records: Any = self._records.values()
        if kind is not None:
            key = str(kind)
            records = [record for record in records if str(record.kind) == key]
        return sorted(records, key=lambda record: (str(record.kind), record.name))

    def filter(
        self,
        kind: RegistryRecordKind | str | None = None,
        **attribute_equals: Any,
    ) -> list[RegistryRecord]:
        """List records whose discovery attributes match every predicate."""

        return [
            record
            for record in self.list(kind)
            if all(record.attributes.get(key) == value for key, value in attribute_equals.items())
        ]

    def names(self, kind: RegistryRecordKind | str) -> list[str]:
        """Return sorted names for one catalog kind."""

        return [record.name for record in self.list(kind)]

    def identity_compatible(
        self,
        kind: RegistryRecordKind | str | None = None,
        *,
        workload_ref: str | None = None,
        actor_binding_ref: str | None = None,
        audience: str | None = None,
    ) -> list[RegistryRecord]:
        """Return records with compatible descriptive identity requirements."""

        return [
            record
            for record in self.list(kind)
            if record.identity is None
            or record.identity.compatible(
                workload_ref=workload_ref,
                actor_binding_ref=actor_binding_ref,
                audience=audience,
            )
        ]

    def __len__(self) -> int:
        return len(self._records)

    def __contains__(self, record: RegistryRecord | tuple[str, str]) -> bool:
        key = record.key if isinstance(record, RegistryRecord) else record
        return key in self._records
