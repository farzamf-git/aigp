"""Provider-neutral immutable contracts for governed continuous delivery.

The models describe promotion policy, release provenance, candidate and rollback
references, and the evidence produced while moving a release between
environments. They contain no AWS or application-specific resource types.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema


class PromotionState(StrEnum):
    """States in the governed promotion lifecycle."""

    REQUESTED = "requested"
    RELEASE_VERIFIED = "release_verified"
    AUTHORIZED = "authorized"
    PRE_DEPLOY_GATES_PASSED = "pre_deploy_gates_passed"
    ROLLBACK_POINT_CAPTURED = "rollback_point_captured"
    CANDIDATE_DEPLOYED = "candidate_deployed"
    POST_DEPLOY_GATES_PASSED = "post_deploy_gates_passed"
    PRE_PROMOTION_GATES_PASSED = "pre_promotion_gates_passed"
    CANDIDATE_PROMOTED = "candidate_promoted"
    OBSERVING = "observing"
    FINALIZING = "finalizing"
    SUCCEEDED = "succeeded"
    ROLLING_BACK = "rolling_back"
    ROLLED_BACK = "rolled_back"
    FAILED = "failed"
    ROLLBACK_FAILED = "rollback_failed"
    RECONCILIATION_REQUIRED = "reconciliation_required"


TERMINAL_STATES = frozenset(
    {
        PromotionState.SUCCEEDED,
        PromotionState.ROLLED_BACK,
        PromotionState.FAILED,
        PromotionState.ROLLBACK_FAILED,
        PromotionState.RECONCILIATION_REQUIRED,
    }
)


class GatePhase(StrEnum):
    """When a promotion gate executes."""

    PRE_DEPLOY = "pre_deploy"
    POST_DEPLOY = "post_deploy"
    PRE_PROMOTION = "pre_promotion"


class EvidenceOutcome(StrEnum):
    """Normalized outcome for every control and deployment operation."""

    PASSED = "passed"
    FAILED = "failed"
    ERROR = "error"
    SKIPPED = "skipped"
    UNCERTAIN = "uncertain"


class EvidenceKind(StrEnum):
    """Kinds of evidence understood by the orchestration engine."""

    RELEASE_VERIFICATION = "release_verification"
    AUTHORIZATION = "authorization"
    GATE = "gate"
    ROLLBACK_CAPTURE = "rollback_capture"
    CANDIDATE_DEPLOYMENT = "candidate_deployment"
    PROMOTION = "promotion"
    OBSERVATION = "observation"
    FINALIZATION = "finalization"
    ROLLBACK = "rollback"


EvidenceAttribute = str | int | float | bool | None


class ArtifactBindingMode(StrEnum):
    """How strictly a candidate must bind to CI-approved deployable artifacts."""

    RELEASE_ID = "release_id"
    EXACT = "exact"


class VerificationScope(StrEnum):
    """Claims a post-deploy verifier is permitted to make."""

    FULL = "full"
    RELEASE_POINTER = "release_pointer"

    @property
    def requires_workload_alarms(self) -> bool:
        return self is VerificationScope.FULL

    @property
    def requires_exact_artifact_binding(self) -> bool:
        return self is VerificationScope.FULL

    @classmethod
    def parse(cls, value: str) -> VerificationScope:
        normalized = value.strip().lower().replace("-", "_")
        try:
            return cls(normalized)
        except ValueError as error:
            raise ValueError(f"unsupported verification scope: {value}") from error


class VerificationContract(ImmutableSchema):
    """Exact claims permitted and required for one verification scope."""

    scope: VerificationScope
    require_exact_applied_artifact_binding: bool
    require_workload_alarm_verification: bool

    @classmethod
    def for_scope(cls, scope: VerificationScope | str) -> VerificationContract:
        """Build the canonical claim contract for ``scope``."""

        resolved = scope if isinstance(scope, VerificationScope) else VerificationScope.parse(scope)
        return cls(
            scope=resolved,
            require_exact_applied_artifact_binding=resolved.requires_exact_artifact_binding,
            require_workload_alarm_verification=resolved.requires_workload_alarms,
        )

    @model_validator(mode="after")
    def claims_must_match_scope(self) -> VerificationContract:
        expected_exact = self.scope.requires_exact_artifact_binding
        expected_alarms = self.scope.requires_workload_alarms
        if (
            self.require_exact_applied_artifact_binding != expected_exact
            or self.require_workload_alarm_verification != expected_alarms
        ):
            raise ValueError(
                "verification claims must exactly match the reusable verification scope"
            )
        return self


class DeployableArtifact(ImmutableSchema):
    """One immutable deployable approved by CI or reported by deployment.

    ``immutable_ref`` is provider-neutral and identifies one immutable object
    or version. ``digest`` independently binds its exact bytes.
    """

    artifact_id: str = Field(min_length=1, max_length=256)
    immutable_ref: str = Field(min_length=1, max_length=2048)
    digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    media_type: str | None = Field(default=None, max_length=256)


class CertificationSuiteBinding(ImmutableSchema):
    """Exact evidence tuple bound into a signed release manifest.

    Producers remain responsible for creating and storing the platform,
    workload-adoption, and evaluation evidence. CD consumes only their
    content digests plus the source identity and release digests needed to
    prove that one internally consistent certification set is being promoted.
    """

    policy_id: str = Field(
        default="agentic-certification-suite@v1",
        min_length=1,
        max_length=256,
        pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.:/@+-]{0,255}$",
    )
    harness_plan_digest: str = Field(pattern=r"^[0-9a-f]{32,128}$")
    workload_adoption_digest: str = Field(pattern=r"^[0-9a-f]{32,128}$")
    evaluation_evidence_digest: str = Field(pattern=r"^[0-9a-f]{32,128}$")
    source_revision: str = Field(min_length=1, max_length=256)
    source_fingerprint: str = Field(pattern=r"^[0-9a-f]{32,128}$")
    release_artifact_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class SignedReleaseReference(ImmutableSchema):
    """Reference to the immutable, signed output of CI.

    The CD engine never rebuilds an artifact. It verifies and promotes this
    exact release manifest and artifact digest.
    """

    release_id: str = Field(min_length=1, max_length=256)
    manifest_uri: str = Field(min_length=1, max_length=2048)
    manifest_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    artifact_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    signature_ref: str = Field(min_length=1, max_length=2048)
    signer_ref: str = Field(min_length=1, max_length=1024)
    source_revision: str = Field(min_length=1, max_length=256)
    deployable_artifacts: tuple[DeployableArtifact, ...] = ()
    certification_suite: CertificationSuiteBinding | None = None

    @model_validator(mode="after")
    def validate_deployable_artifacts(self) -> SignedReleaseReference:
        identities = [artifact.artifact_id for artifact in self.deployable_artifacts]
        if len(identities) != len(set(identities)):
            raise ValueError("deployable artifact IDs must be unique")
        return self


class GateRequirement(ImmutableSchema):
    """One named, injected control required by an environment policy."""

    name: str = Field(min_length=1, max_length=128)
    phase: GatePhase
    required: bool = True
    policy_ref: str | None = Field(default=None, max_length=1024)
    description: str = Field(default="", max_length=512)


class ObservationPolicy(ImmutableSchema):
    """Requirements for the post-cutover observation window."""

    duration_seconds: int = Field(default=300, ge=0, le=86400)
    minimum_samples: int = Field(default=1, ge=1, le=100000)
    maximum_failed_samples: int = Field(default=0, ge=0, le=100000)


class EnvironmentPolicy(ImmutableSchema):
    """Governance policy for promotion into one environment."""

    policy_id: str = Field(min_length=1, max_length=256)
    version: str = Field(min_length=1, max_length=128)
    environment: str = Field(min_length=1, max_length=128)
    allowed_source_environments: frozenset[str] = Field(min_length=1)
    gates: tuple[GateRequirement, ...] = ()
    observation: ObservationPolicy = Field(default_factory=ObservationPolicy)
    require_rollback_point: bool = True
    artifact_binding_mode: ArtifactBindingMode = ArtifactBindingMode.RELEASE_ID
    require_certification_suite_binding: bool = False
    require_current_mutation_authority: bool = False

    @model_validator(mode="after")
    def validate_gate_identity(self) -> EnvironmentPolicy:
        identities = [(gate.phase, gate.name) for gate in self.gates]
        if len(identities) != len(set(identities)):
            raise ValueError("gate names must be unique within each phase")
        return self

    @property
    def ref(self) -> str:
        """Stable policy reference included in promotion evidence."""

        return f"{self.policy_id}@{self.version}"

    def gates_for(self, phase: GatePhase) -> tuple[GateRequirement, ...]:
        """Return gates for ``phase`` in declared order."""

        return tuple(gate for gate in self.gates if gate.phase == phase)


class PromotionRequest(ImmutableSchema):
    """Request to promote one signed release between environments."""

    promotion_id: str = Field(min_length=1, max_length=256)
    release: SignedReleaseReference
    source_environment: str = Field(min_length=1, max_length=128)
    target_environment: str = Field(min_length=1, max_length=128)
    requested_by: str = Field(min_length=1, max_length=512)
    correlation_id: str = Field(min_length=1, max_length=256)
    attributes: dict[str, EvidenceAttribute] = Field(default_factory=dict)

    @model_validator(mode="after")
    def environments_must_differ(self) -> PromotionRequest:
        if self.source_environment == self.target_environment:
            raise ValueError("source and target environments must differ")
        return self


class CandidateDeployment(ImmutableSchema):
    """Opaque reference to the deployed candidate produced by a deployment port."""

    candidate_id: str = Field(min_length=1, max_length=256)
    release_id: str = Field(min_length=1, max_length=256)
    environment: str = Field(min_length=1, max_length=128)
    deployment_ref: str = Field(min_length=1, max_length=2048)
    component_refs: dict[str, str] = Field(default_factory=dict)
    applied_artifacts: tuple[DeployableArtifact, ...] = ()
    deployed_at: datetime

    @model_validator(mode="after")
    def validate_applied_artifacts(self) -> CandidateDeployment:
        identities = [artifact.artifact_id for artifact in self.applied_artifacts]
        if len(identities) != len(set(identities)):
            raise ValueError("applied artifact IDs must be unique")
        return self


class RollbackPoint(ImmutableSchema):
    """Exact previous state needed to reverse a candidate or cutover."""

    rollback_id: str = Field(min_length=1, max_length=256)
    environment: str = Field(min_length=1, max_length=128)
    previous_release_id: str | None = Field(default=None, max_length=256)
    resource_refs: dict[str, str] = Field(default_factory=dict)
    captured_at: datetime


class PromotionEvidence(ImmutableSchema):
    """PII-free evidence for one control or deployment operation."""

    evidence_id: str = Field(min_length=1, max_length=256)
    kind: EvidenceKind
    outcome: EvidenceOutcome
    summary: str = Field(min_length=1, max_length=512)
    produced_by: str = Field(min_length=1, max_length=256)
    observed_at: datetime
    artifact_ref: str | None = Field(default=None, max_length=2048)
    attributes: dict[str, EvidenceAttribute] = Field(default_factory=dict)


class GateEvidence(PromotionEvidence):
    """Evidence produced by a named gate evaluator."""

    kind: Literal[EvidenceKind.GATE] = EvidenceKind.GATE
    gate_name: str = Field(min_length=1, max_length=128)
    phase: GatePhase


class ObservationEvidence(PromotionEvidence):
    """Aggregate evidence from the bounded post-cutover observation window."""

    kind: Literal[EvidenceKind.OBSERVATION] = EvidenceKind.OBSERVATION
    sample_count: int = Field(ge=0)
    passed_samples: int = Field(ge=0)
    failed_samples: int = Field(ge=0)
    window_started_at: datetime
    window_ended_at: datetime

    @model_validator(mode="after")
    def validate_samples(self) -> ObservationEvidence:
        if self.passed_samples + self.failed_samples != self.sample_count:
            raise ValueError("passed_samples + failed_samples must equal sample_count")
        if self.window_ended_at < self.window_started_at:
            raise ValueError("observation window cannot end before it starts")
        return self


type PromotionEvidenceRecord = GateEvidence | ObservationEvidence | PromotionEvidence


class PromotionFailure(ImmutableSchema):
    """Safe terminal failure detail; raw exception messages are never captured."""

    stage: str = Field(min_length=1, max_length=128)
    code: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=512)
    evidence_id: str | None = Field(default=None, max_length=256)


class StateTransition(ImmutableSchema):
    """One validated state transition in sequence order."""

    sequence: int = Field(ge=0)
    previous_state: PromotionState | None = None
    state: PromotionState
    reason: str = Field(min_length=1, max_length=256)
    occurred_at: datetime
    evidence_ids: tuple[str, ...] = ()


class PromotionContext(ImmutableSchema):
    """Read-only context supplied to each injected gate."""

    request: PromotionRequest
    policy: EnvironmentPolicy
    state: PromotionState
    candidate: CandidateDeployment | None = None
    rollback_point: RollbackPoint | None = None
    evidence: tuple[PromotionEvidenceRecord, ...] = ()


class PromotionResult(ImmutableSchema):
    """Complete result and audit evidence for one promotion attempt."""

    request: PromotionRequest
    policy_ref: str
    state: PromotionState
    candidate: CandidateDeployment | None = None
    rollback_point: RollbackPoint | None = None
    evidence: tuple[PromotionEvidenceRecord, ...] = ()
    transitions: tuple[StateTransition, ...] = ()
    failure: PromotionFailure | None = None

    @property
    def succeeded(self) -> bool:
        """Whether the release completed promotion and observation."""

        return self.state == PromotionState.SUCCEEDED

    @property
    def terminal(self) -> bool:
        """Whether no automatic transition remains."""

        return self.state in TERMINAL_STATES

    @property
    def requires_reconciliation(self) -> bool:
        """Whether external recovery must resolve an unconfirmed effect.

        No automatic transition remains, but this is not a confirmed business
        failure or proof that rollback restored the original state.
        """

        return self.state is PromotionState.RECONCILIATION_REQUIRED

    def evidence_by_kind(self, kind: EvidenceKind) -> tuple[PromotionEvidence, ...]:
        """Return evidence of one kind in emission order."""

        return tuple(item for item in self.evidence if item.kind == kind)


def safe_exception_attributes(error: Exception) -> dict[str, Any]:
    """Return non-sensitive exception metadata suitable for evidence."""

    return {"error_type": type(error).__name__}
