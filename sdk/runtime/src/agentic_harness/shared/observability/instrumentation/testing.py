"""Deterministic in-memory test support."""

from __future__ import annotations

from agentic_harness.shared.observability.instrumentation.models import (
    TelemetryRecord,
    TelemetryRecordKind,
)


class InMemoryTelemetryRecorder:
    """Collect normalized records without installing an OTel SDK/exporter."""

    def __init__(self) -> None:
        self.records: list[TelemetryRecord] = []

    def record(self, record: TelemetryRecord) -> None:
        self.records.append(record)

    def by_kind(self, kind: TelemetryRecordKind | str) -> list[TelemetryRecord]:
        """Return records of one kind in emission order."""

        resolved = TelemetryRecordKind(kind)
        return [record for record in self.records if record.kind is resolved]

    def clear(self) -> None:
        """Remove all captured records."""

        self.records.clear()
