"""Ownership-first Prompt capability for reusable agentic applications.

The package keeps a concise compatibility API while canonical implementations
live under explicit ownership folders: artifacts, composition, resolution,
governance, lifecycle, stores, evidence, and integrations.
"""

from agentic_harness.shared.prompts.artifacts import (
    PromptArtifact,
    PromptReference,
    PromptSection,
    ResolvedPrompt,
    content_hash,
)
from agentic_harness.shared.prompts.composition import (
    CompiledPrompt,
    DeclaredSectionOrder,
    PromptBudgetPolicy,
    PromptSectionOrder,
    PromptSlotSpec,
    PromptVariableRenderer,
    RuntimeContextSection,
    RuntimeContextView,
    compile_runtime_prompt,
    compose,
)
from agentic_harness.shared.prompts.config import BasePromptGovernanceConfig, PromptConfig
from agentic_harness.shared.prompts.evidence import (
    PromptEvidenceContext,
    PromptLifecycleEvent,
    PromptLifecycleEvidence,
    PromptLifecycleHook,
)
from agentic_harness.shared.prompts.governance import (
    PromptAnalysis,
    PromptFinding,
    PromptPolicy,
    PromptPolicyViolation,
    PromptSectionAnalysis,
    analyze_prompt,
    estimate_tokens,
)
from agentic_harness.shared.prompts.integrations import (
    MemoryPromptArtifactCache,
    PromptArtifactCache,
    PromptEvaluationGate,
)
from agentic_harness.shared.prompts.integrations.agentcore import (
    AgentCoreConfigBundleProvider,
    PromptOptimizationCandidate,
    PromptOptimizationProvider,
)
from agentic_harness.shared.prompts.integrations.aws import S3PromptStore
from agentic_harness.shared.prompts.lifecycle import (
    PromptActivationStore,
    PromptPublisher,
    PromptRollbackManager,
    PromptVersionRecord,
    PromptVersionState,
)
from agentic_harness.shared.prompts.references import PromptReferenceCatalog, PromptReferenceSpec
from agentic_harness.shared.prompts.resolution import (
    PromptBundleProvider,
    PromptResolver,
    select_prompt_version,
)
from agentic_harness.shared.prompts.stores import (
    LocalPromptStore,
    MemoryPromptStore,
    PromptStore,
    PromptStoreError,
)

__all__ = [
    # owner-local configuration
    "BasePromptGovernanceConfig",
    "PromptConfig",
    # artifacts
    "PromptArtifact",
    "CompiledPrompt",
    "PromptReference",
    "PromptSection",
    "ResolvedPrompt",
    "content_hash",
    # composition
    "DeclaredSectionOrder",
    "PromptBudgetPolicy",
    "PromptSectionOrder",
    "PromptSlotSpec",
    "PromptVariableRenderer",
    "RuntimeContextSection",
    "RuntimeContextView",
    "compile_runtime_prompt",
    "compose",
    # resolution and stores
    "PromptBundleProvider",
    "PromptResolver",
    "PromptReferenceCatalog",
    "PromptReferenceSpec",
    "select_prompt_version",
    "LocalPromptStore",
    "MemoryPromptStore",
    "PromptStore",
    "PromptStoreError",
    "S3PromptStore",
    # deterministic governance
    "PromptAnalysis",
    "PromptFinding",
    "PromptPolicy",
    "PromptPolicyViolation",
    "PromptSectionAnalysis",
    "analyze_prompt",
    "estimate_tokens",
    # lifecycle
    "PromptActivationStore",
    "PromptPublisher",
    "PromptRollbackManager",
    "PromptVersionRecord",
    "PromptVersionState",
    # evidence
    "PromptEvidenceContext",
    "PromptLifecycleEvent",
    "PromptLifecycleEvidence",
    "PromptLifecycleHook",
    # integration ports and adapters
    "AgentCoreConfigBundleProvider",
    "MemoryPromptArtifactCache",
    "PromptArtifactCache",
    "PromptEvaluationGate",
    "PromptOptimizationCandidate",
    "PromptOptimizationProvider",
]
