"""Optional adapters connecting cache mechanics to other AIGP capabilities."""

from agentic_harness.execution.cache.integrations.adapters import (
    AgenticObservabilityHook,
    ContractValidationHook,
    reference_digest,
    scope_from_identity,
    scope_from_identity_evidence,
    validation_chain,
)
from agentic_harness.execution.cache.integrations.context import CacheIntegration
from agentic_harness.execution.cache.integrations.context_sources import (
    HarnessContextSourceCache,
)

__all__ = [
    "AgenticObservabilityHook",
    "CacheIntegration",
    "HarnessContextSourceCache",
    "ContractValidationHook",
    "reference_digest",
    "scope_from_identity",
    "scope_from_identity_evidence",
    "validation_chain",
]
