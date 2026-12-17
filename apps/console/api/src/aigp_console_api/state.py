"""Thread-safe local state used by development and deterministic tests."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import RLock

from agentic_harness.control_plane.routing import (
    BreakerSnapshot,
    TargetAvailabilityOverride,
)
from agentic_harness.core import ControlProfileManifest
from agentic_harness.core.gateway_policies import GatewayPolicySet
from aigp_console_api.contracts import (
    AgenticSystemManifest,
    ConsoleApproval,
    ConsoleDeploymentTarget,
    ConsoleEvent,
    ConsoleJob,
    ControlActivation,
    ControlDraft,
    ControlEvent,
    DeploymentReviewProjection,
    EvidenceProjection,
    HealthProjection,
    IdempotencyRecord,
    PromotionProjection,
    ReleaseCandidate,
    ReviewProjection,
    ScopeRef,
    WorkerDocument,
)
from aigp_console_api.control_bundles import ControlBundleHead
from aigp_console_api.control_configuration_contracts import ControlConfigurationRecord
from aigp_console_api.enterprise_contracts import (
    ArchiveRecord,
    CandidateAvailability,
    CandidateNomination,
    EnterpriseGovernance,
    GovernanceFence,
    RuntimeObservation,
)
from aigp_console_api.observability_contracts import Finding
from aigp_console_api.operations_contracts import (
    AssetOwnership,
    BuildChoices,
    BuildSetup,
    ResourceInstance,
)
from aigp_console_api.qualification import ReleaseEvent, ReleaseRecord
from aigp_console_api.spokes import SpokeRecord
from aigp_console_api.use_case_registry import BindingPlan, UseCaseDeletion, UseCaseRecord


@dataclass(slots=True)
class ConsoleState:
    """The Console's state maps; hosted Consoles back them with DynamoDB."""
    persist_transaction: Callable | None = None
    marketplace_service: object | None = None
    lock: RLock = field(default_factory=RLock)
    scopes: dict[str, ScopeRef] = field(default_factory=dict)
    # Deployment-approved presentation metadata, separate from authority and
    # immutable application/registration records.
    application_ownership: dict[str, AssetOwnership] = field(default_factory=dict)
    drafts: dict[str, ControlDraft] = field(default_factory=dict)
    profiles: dict[str, ControlProfileManifest] = field(default_factory=dict)
    activations: dict[str, ControlActivation] = field(default_factory=dict)
    control_events: dict[str, ControlEvent] = field(default_factory=dict)
    control_bundle_heads: dict[str, ControlBundleHead] = field(default_factory=dict)
    gateway_policy_sets: dict[str, GatewayPolicySet] = field(default_factory=dict)
    release_records: dict[str, ReleaseRecord] = field(default_factory=dict)
    release_outbox: dict[str, ReleaseEvent] = field(default_factory=dict)
    spokes: dict[str, SpokeRecord] = field(default_factory=dict)
    systems: dict[str, AgenticSystemManifest] = field(default_factory=dict)
    candidates: dict[str, ReleaseCandidate] = field(default_factory=dict)
    promotions: dict[str, PromotionProjection] = field(default_factory=dict)
    jobs: dict[str, ConsoleJob] = field(default_factory=dict)
    job_events: dict[str, list[ConsoleEvent]] = field(default_factory=dict)
    breaker_snapshots: list[BreakerSnapshot] = field(default_factory=list)
    overrides: dict[str, TargetAvailabilityOverride] = field(default_factory=dict)
    health: dict[str, HealthProjection] = field(default_factory=dict)
    reviews: dict[str, ReviewProjection] = field(default_factory=dict)
    evidence: dict[str, EvidenceProjection] = field(default_factory=dict)
    idempotency: dict[str, IdempotencyRecord] = field(default_factory=dict)
    targets: dict[str, ConsoleDeploymentTarget] = field(default_factory=dict)
    deployment_reviews: dict[str, DeploymentReviewProjection] = field(default_factory=dict)
    approvals: dict[str, ConsoleApproval] = field(default_factory=dict)
    worker_documents: dict[str, WorkerDocument] = field(default_factory=dict)
    # Hook-up attempts, their latest-run pointers and executor-action receipts: API-written, apart from the
    # worker's documents (the API role may write `hookups`, never `worker-documents`).
    hookups: dict[str, WorkerDocument] = field(default_factory=dict)
    source_revisions: dict[str, str] = field(default_factory=dict)
    governance: dict[str, EnterpriseGovernance] = field(default_factory=dict)
    nominations: dict[str, CandidateNomination] = field(default_factory=dict)
    archives: dict[str, ArchiveRecord] = field(default_factory=dict)
    candidate_systems: dict[str, AgenticSystemManifest] = field(default_factory=dict)
    candidate_availability: dict[str, CandidateAvailability] = field(default_factory=dict)
    governance_fences: dict[str, GovernanceFence] = field(default_factory=dict)
    runtime_observations: dict[str, RuntimeObservation] = field(default_factory=dict)
    configured_runtime_observations: dict[str, RuntimeObservation] = field(default_factory=dict)
    build_setups: dict[str, BuildSetup] = field(default_factory=dict)
    configured_build_choices: dict[str, BuildChoices] = field(default_factory=dict)
    configured_resources: dict[str, ResourceInstance] = field(default_factory=dict)
    control_configurations: dict[str, ControlConfigurationRecord] = field(default_factory=dict)
    findings: dict[str, Finding] = field(default_factory=dict)
    # The use-case registry (T8.5): approved heads by id, and every version by "<id>@<version>".
    use_cases: dict[str, UseCaseRecord] = field(default_factory=dict)
    use_case_versions: dict[str, UseCaseRecord] = field(default_factory=dict)
    # T8.13: the provisioning flow's pending binding change set per use case (the Controller approves its digest).
    binding_plans: dict[str, BindingPlan] = field(default_factory=dict)
    # Append-only use-case deletion receipts (owner decision 12 Dec); they outlive the deleted records.
    use_case_deletions: dict[str, UseCaseDeletion] = field(default_factory=dict)


def state_from_environment() -> ConsoleState:
    """Select durable AWS state only when a hosted deployment configures it."""

    table_name = os.getenv("AIGP_CONSOLE_STATE_TABLE")
    if not table_name:
        return ConsoleState()
    from aigp_console_api.providers.aws.state import dynamo_console_state

    return dynamo_console_state(
        table_name=table_name,
        region_name=os.getenv("AWS_REGION"),
    )


__all__ = ["ConsoleState", "state_from_environment"]
