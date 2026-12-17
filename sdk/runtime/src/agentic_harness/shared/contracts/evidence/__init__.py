"""Compatibility facade for evidence models, versions, and ports."""

from agentic_harness.shared.contracts.evidence.models import (
    EvidenceAttribute,
    EvidenceEnvelope,
    EvidenceScalar,
    EvidenceValue,
    IntegrationStatus,
    SafeReference,
)
from agentic_harness.shared.contracts.evidence.ports import (
    AuditSink,
    ReferenceFactory,
    TelemetrySink,
)
from agentic_harness.shared.contracts.evidence.versioning import (
    EVIDENCE_SCHEMA_VERSION,
    INTEGRATION_STATUS_SCHEMA_VERSION,
    SchemaVersion,
    require_compatible_version,
)

__all__ = [
    "AuditSink",
    "EVIDENCE_SCHEMA_VERSION",
    "EvidenceAttribute",
    "EvidenceEnvelope",
    "EvidenceScalar",
    "EvidenceValue",
    "INTEGRATION_STATUS_SCHEMA_VERSION",
    "IntegrationStatus",
    "ReferenceFactory",
    "SafeReference",
    "SchemaVersion",
    "TelemetrySink",
    "require_compatible_version",
]
