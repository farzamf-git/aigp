"""Compatibility facade for evidence completeness evaluation."""

from agentic_harness.shared.observability.evidence.completeness import (
    CompletenessEvaluation,
    EvidenceGap,
    EvidenceGapKind,
    EvidenceRequirement,
    evaluate_completeness,
)

__all__ = [
    "CompletenessEvaluation",
    "EvidenceGap",
    "EvidenceGapKind",
    "EvidenceRequirement",
    "evaluate_completeness",
]
