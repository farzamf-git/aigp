"""Reusable durable lifecycle, coordination, replay, and backend mechanisms.

Orchestration owns business graph/order. Durable consumes a ``TransitionProvider``
and owns stable execution identity, attempts, claims/leases/fencing, checkpoints,
wait/resume/cancel/compensation, replay compatibility, and backend adapters.

``DurableEngine`` and ``agentic_harness.execution.durable.temporal`` remain compatibility surfaces.
New consumers should compose ``DurableCoordinator`` with a backend, authority
gate, Orchestration transition provider, and evidence sink.
"""

from agentic_harness.execution.durable.config import BaseDurableConfig, BaseTemporalConfig
from agentic_harness.execution.durable.contracts import (
    CancelCommand,
    CompensationCommand,
    DurableExecutionCommand,
    ExecutionRef,
    ExecutionStatus,
    ExternalWait,
    ResumeCommand,
    ReuseKind,
    StepAttempt,
    StepCheckpoint,
    StepOutcome,
    SuspendCommand,
)
from agentic_harness.execution.durable.coordination import LeasePolicy, StepClaim
from agentic_harness.execution.durable.engine import DurableEngine
from agentic_harness.execution.durable.errors import (
    ClaimConflictError,
    DeadLetteredError,
    DurableError,
    DurableValidationError,
    ExecutionCancelledError,
    IdempotencyConflictError,
    InvalidLifecycleTransitionError,
    ProductionProfileError,
    StaleFencingTokenError,
)
from agentic_harness.execution.durable.integrations import (
    TEMPORAL_WORKER_IMAGE,
    AuthorityGate,
    CheckpointStore,
    ContinuationStore,
    DurableEvidenceSink,
    DurableStepRunner,
    IdentityEvidenceProvider,
    JourneyProvider,
    ReuseDecision,
    ReuseProvider,
    ReviewResolution,
    ReviewResumeAdapter,
    ReviewResumeCommandPort,
    SpanContextProvider,
    StepAuthorityValidator,
    StepRunner,
    TransitionProvider,
)
from agentic_harness.execution.durable.lifecycle import DurableCoordinator
from agentic_harness.execution.durable.persistence import InMemoryDurableStore
from agentic_harness.execution.durable.profiles import (
    ProductionProfile,
    StandaloneProfile,
    validate_production_config,
)
from agentic_harness.execution.durable.replay import (
    CompatibilityPolicy,
    PermitAllAuthorityGate,
    SequenceTransitionProvider,
)

__all__ = [
    "AuthorityGate",
    "BaseDurableConfig",
    "BaseTemporalConfig",
    "CancelCommand",
    "CheckpointStore",
    "ClaimConflictError",
    "CompatibilityPolicy",
    "CompensationCommand",
    "ContinuationStore",
    "DeadLetteredError",
    "DurableCoordinator",
    "DurableEngine",
    "DurableError",
    "DurableEvidenceSink",
    "DurableExecutionCommand",
    "DurableStepRunner",
    "DurableValidationError",
    "ExecutionCancelledError",
    "ExecutionRef",
    "ExecutionStatus",
    "ExternalWait",
    "IdempotencyConflictError",
    "IdentityEvidenceProvider",
    "InMemoryDurableStore",
    "InvalidLifecycleTransitionError",
    "JourneyProvider",
    "LeasePolicy",
    "PermitAllAuthorityGate",
    "ProductionProfile",
    "ProductionProfileError",
    "ResumeCommand",
    "ReviewResolution",
    "ReviewResumeAdapter",
    "ReviewResumeCommandPort",
    "ReuseDecision",
    "ReuseKind",
    "ReuseProvider",
    "SequenceTransitionProvider",
    "SpanContextProvider",
    "StandaloneProfile",
    "StaleFencingTokenError",
    "StepAttempt",
    "StepAuthorityValidator",
    "StepCheckpoint",
    "StepClaim",
    "StepOutcome",
    "StepRunner",
    "TEMPORAL_WORKER_IMAGE",
    "SuspendCommand",
    "TransitionProvider",
    "validate_production_config",
]
