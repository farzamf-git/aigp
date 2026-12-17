"""Provider-neutral contracts for component, interface, agent, and context boundaries.

``agentic_harness.shared.contracts`` is the foundation the rest of the platform inherits from:

- **Base schema types** (:mod:`agentic_harness.shared.contracts.schema`): a frozen immutable
  model base, generic field/confidence wrappers, common enums, and a
  ``MockConfig`` for simulated services. Application and library models subclass
  these instead of re-declaring conventions.
- **Component contracts** (:mod:`agentic_harness.shared.contracts.components`): boundary
  definitions and payload-neutral envelopes.
- **Interfaces** (:mod:`agentic_harness.shared.contracts.interfaces`): canonical API, MCP,
  tool, and structured-output definitions, bindings, projections, catalogs,
  and compatibility analysis.
- **Agent handoffs** (:mod:`agentic_harness.shared.contracts.agents`): strict invocation
  envelopes, bounded context metadata, safe identity references, and a
  discriminated outcome taxonomy.
- **Agent contract bindings** (:mod:`agentic_harness.shared.contracts.agents.bindings`):
  reusable validation/catalog machinery bound to application-owned Pydantic
  input and output models.
- **Evidence contracts** (:mod:`agentic_harness.shared.contracts.evidence`): immutable,
  provider-neutral evidence envelopes, opaque safe references, integration
  status, and sink/factory protocols.
- **Execution contracts** (:mod:`agentic_harness.shared.contracts.execution`): immutable
  invocation, session, response, trace, request-context, and host/client ports.
- **Guardrail contract** (:mod:`agentic_harness.shared.contracts.guardrails`): the ``Guardrail``
  protocol every guardrail engine implements — its plane, stage, and optional
  binding to a prompt reference.
- **Context firewall** (:mod:`agentic_harness.shared.contracts.context`): a generic,
  domain-agnostic scoped-context validator (least-privilege context passing)
  that host apps parameterize with their own per-component contracts.

The package depends only on ``pydantic`` and the standard library. It never
imports application, agent, deployment, or other AIGP capability code.
"""

from agentic_harness.shared.contracts.agents import (
    AGENT_OUTCOME_ADAPTER,
    HANDOFF_SCHEMA_VERSION,
    AgentAcceptedAsync,
    AgentContextMetadata,
    AgentContractCatalog,
    AgentError,
    AgentInputRequirement,
    AgentInvocation,
    AgentNeedsInput,
    AgentOutcome,
    AgentSuccess,
    BoundAgentContract,
    validate_agent_outcome,
)
from agentic_harness.shared.contracts.artifacts import DeployableImageRequirement
from agentic_harness.shared.contracts.components import (
    ComponentContract,
    ContractEnvelope,
    ContractKind,
)
from agentic_harness.shared.contracts.context import (
    ContextContract,
    ContextFinding,
    ContextFindingCode,
    ContextFirewall,
    ContextLeakageError,
)
from agentic_harness.shared.contracts.evidence import (
    EVIDENCE_SCHEMA_VERSION,
    INTEGRATION_STATUS_SCHEMA_VERSION,
    AuditSink,
    EvidenceAttribute,
    EvidenceEnvelope,
    EvidenceScalar,
    EvidenceValue,
    IntegrationStatus,
    ReferenceFactory,
    SafeReference,
    SchemaVersion,
    TelemetrySink,
    require_compatible_version,
)
from agentic_harness.shared.contracts.execution import (
    McpInvocation,
    RuntimeHostAdapter,
    RuntimeHostKind,
    RuntimeHostTarget,
    RuntimeInvocation,
    RuntimeProtocol,
    RuntimeRef,
    RuntimeRequestContext,
    RuntimeResponse,
    RuntimeSession,
    TraceContext,
)
from agentic_harness.shared.contracts.guardrails import (
    Guardrail,
    GuardrailPlane,
    GuardrailStage,
    PromptBinding,
)
from agentic_harness.shared.contracts.inference import (
    InferenceApi,
    InferenceCapabilities,
    InferenceEndpoint,
    InferenceInvocation,
    InferenceInvoker,
    InferenceResponse,
    InferenceStreamEvent,
    InferenceTarget,
    InferenceUsage,
    StreamingInferenceInvoker,
)
from agentic_harness.shared.contracts.interfaces import (
    BoundInterfaceContract,
    CompatibilityLevel,
    CompatibilityReport,
    ContractCatalog,
    ErrorContract,
    IdempotencySemantics,
    InterfaceContract,
    InterfaceKind,
    PaginationSemantics,
    SchemaChange,
    compare_contracts,
)
from agentic_harness.shared.contracts.schema import (
    ApprovalStatus,
    BaseSchema,
    ConfidenceLevel,
    ExtractedValue,
    ImmutableSchema,
    MockConfig,
)

__all__ = [
    # schema base
    "BaseSchema",
    "ImmutableSchema",
    "InferenceApi",
    "InferenceCapabilities",
    "InferenceEndpoint",
    "InferenceInvocation",
    "InferenceInvoker",
    "InferenceResponse",
    "InferenceStreamEvent",
    "InferenceTarget",
    "InferenceUsage",
    "ExtractedValue",
    "ConfidenceLevel",
    "ApprovalStatus",
    "MockConfig",
    # component contracts
    "ComponentContract",
    "ContractEnvelope",
    "ContractKind",
    "AgentContractCatalog",
    "BoundAgentContract",
    "DeployableImageRequirement",
    # typed agent handoffs
    "AGENT_OUTCOME_ADAPTER",
    "HANDOFF_SCHEMA_VERSION",
    "AgentAcceptedAsync",
    "AgentContextMetadata",
    "AgentError",
    "AgentInputRequirement",
    "AgentInvocation",
    "AgentNeedsInput",
    "AgentOutcome",
    "AgentSuccess",
    "validate_agent_outcome",
    # generic evidence contracts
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
    "StreamingInferenceInvoker",
    "SchemaVersion",
    "TelemetrySink",
    "require_compatible_version",
    # execution boundaries
    "McpInvocation",
    "RuntimeHostAdapter",
    "RuntimeHostKind",
    "RuntimeHostTarget",
    "RuntimeInvocation",
    "RuntimeProtocol",
    "RuntimeRef",
    "RuntimeRequestContext",
    "RuntimeResponse",
    "RuntimeSession",
    "TraceContext",
    # public protocol and structured-output contracts
    "BoundInterfaceContract",
    "CompatibilityLevel",
    "CompatibilityReport",
    "ContractCatalog",
    "ErrorContract",
    "IdempotencySemantics",
    "InterfaceContract",
    "InterfaceKind",
    "PaginationSemantics",
    "SchemaChange",
    "compare_contracts",
    # guardrail contract
    "Guardrail",
    "GuardrailPlane",
    "GuardrailStage",
    "PromptBinding",
    # context firewall
    "ContextContract",
    "ContextFirewall",
    "ContextFinding",
    "ContextFindingCode",
    "ContextLeakageError",
]
