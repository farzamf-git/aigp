"""Built-in tactics and extension seams."""

from agentic_harness.shared.context.tactics.base import ContextTactic, ContextTacticResult
from agentic_harness.shared.context.tactics.builtin import (
    CallableContextTactic,
    DeduplicateSupersessionTactic,
    DeterministicCompactionTactic,
    PositionAwareRenderingTactic,
    ReferenceOffloadingTactic,
    RelevanceRankingTactic,
    RollingWindowTactic,
    StructuredProjectionTactic,
    builtin_tactics,
)

__all__ = [
    "CallableContextTactic",
    "ContextTactic",
    "ContextTacticResult",
    "DeduplicateSupersessionTactic",
    "DeterministicCompactionTactic",
    "PositionAwareRenderingTactic",
    "ReferenceOffloadingTactic",
    "RelevanceRankingTactic",
    "RollingWindowTactic",
    "StructuredProjectionTactic",
    "builtin_tactics",
]
