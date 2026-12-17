"""Stable public interface for the reusable Cache capability."""

from agentic_harness.execution.cache.backends import (
    ValkeyConnectionSettings,
    ValkeySemanticCacheBackend,
)
from agentic_harness.execution.cache.codecs import JsonCacheCodec
from agentic_harness.execution.cache.contracts import (
    BackendRole,
    BackendRoleBinding,
    BackendRoleBindings,
)
from agentic_harness.execution.cache.coordination import (
    DistributedFillCoordinator,
    FillLease,
    FillLeaseStatus,
)
from agentic_harness.execution.cache.dynamodb import DynamoDBCacheBackend
from agentic_harness.execution.cache.embeddings import (
    BedrockTitanEmbeddingProvider,
    CachedEmbeddingProvider,
    EmbeddingProvider,
)
from agentic_harness.execution.cache.exact import AsyncExactCache
from agentic_harness.execution.cache.integrations import (
    AgenticObservabilityHook,
    CacheIntegration,
    ContractValidationHook,
    HarnessContextSourceCache,
    reference_digest,
    scope_from_identity,
    scope_from_identity_evidence,
    validation_chain,
)
from agentic_harness.execution.cache.keys import (
    CacheKeyFactory,
    canonical_bytes,
    opaque_binary_reference,
    stable_content_digest,
)
from agentic_harness.execution.cache.memory import InMemoryCacheBackend
from agentic_harness.execution.cache.models import (
    CacheClass,
    CacheEntry,
    CacheEvent,
    CacheEvidence,
    CacheKey,
    CacheOutcome,
    CachePolicy,
    CacheScope,
    CacheStatus,
)
from agentic_harness.execution.cache.opensearch import OpenSearchServerlessSemanticBackend
from agentic_harness.execution.cache.profiles import (
    BaseCachingConfig,
    PersistentExactCacheProfile,
    ProductionCacheProfile,
    StandaloneCacheProfile,
)
from agentic_harness.execution.cache.prompt import (
    PromptCacheCapability,
    PromptCachePlan,
    PromptCachePlanner,
    PromptCacheProvider,
    PromptCacheTTL,
    PromptSegment,
    PromptSegmentKind,
    default_bedrock_capabilities,
)
from agentic_harness.execution.cache.protocols import (
    CacheAuthorizer,
    CacheBackend,
    CacheCodec,
    CacheEventHook,
    CacheEvidenceProvider,
    CacheValidationHook,
)
from agentic_harness.execution.cache.semantic import (
    AsyncSemanticCache,
    SemanticCache,
    SemanticCacheBackend,
    SemanticCacheMode,
    SemanticCacheResult,
    SemanticCandidate,
    SemanticDecision,
    SemanticQuery,
    decide_semantic_match,
)
from agentic_harness.execution.cache.semantic_memory import InMemorySemanticBackend
from agentic_harness.execution.cache.service import ExactCache, ExactCacheResult
from agentic_harness.execution.cache.singleflight import AsyncSingleFlight, SingleFlight
from agentic_harness.execution.cache.tools import (
    ToolCacheDecorator,
    ToolExecution,
    ToolInvocation,
    ToolResult,
)

__all__ = [
    "AgenticObservabilityHook",
    "AsyncExactCache",
    "AsyncSemanticCache",
    "AsyncSingleFlight",
    "BackendRole",
    "BackendRoleBinding",
    "BackendRoleBindings",
    "BaseCachingConfig",
    "BedrockTitanEmbeddingProvider",
    "CacheBackend",
    "CacheAuthorizer",
    "CacheClass",
    "CacheCodec",
    "CacheEntry",
    "CacheEvent",
    "CacheEvidence",
    "CacheEventHook",
    "CacheEvidenceProvider",
    "CacheIntegration",
    "CacheKey",
    "CacheKeyFactory",
    "CacheOutcome",
    "CachePolicy",
    "CacheScope",
    "CacheStatus",
    "CacheValidationHook",
    "CachedEmbeddingProvider",
    "ContractValidationHook",
    "DynamoDBCacheBackend",
    "DistributedFillCoordinator",
    "EmbeddingProvider",
    "ExactCache",
    "ExactCacheResult",
    "FillLease",
    "FillLeaseStatus",
    "HarnessContextSourceCache",
    "InMemoryCacheBackend",
    "InMemorySemanticBackend",
    "JsonCacheCodec",
    "OpenSearchServerlessSemanticBackend",
    "PersistentExactCacheProfile",
    "PromptCacheCapability",
    "PromptCachePlan",
    "PromptCachePlanner",
    "PromptCacheProvider",
    "PromptCacheTTL",
    "PromptSegment",
    "PromptSegmentKind",
    "ProductionCacheProfile",
    "SemanticCache",
    "SemanticCacheBackend",
    "SemanticCacheMode",
    "SemanticCacheResult",
    "SemanticCandidate",
    "SemanticDecision",
    "SemanticQuery",
    "SingleFlight",
    "StandaloneCacheProfile",
    "ToolCacheDecorator",
    "ToolExecution",
    "ToolInvocation",
    "ToolResult",
    "ValkeyConnectionSettings",
    "ValkeySemanticCacheBackend",
    "canonical_bytes",
    "decide_semantic_match",
    "default_bedrock_capabilities",
    "opaque_binary_reference",
    "reference_digest",
    "scope_from_identity",
    "scope_from_identity_evidence",
    "stable_content_digest",
    "validation_chain",
]
