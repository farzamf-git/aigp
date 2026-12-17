from __future__ import annotations

from datetime import UTC, datetime, timedelta

from agentic_harness_delivery.cd import (
    ArtifactBindingMode,
    CandidateDeployment,
    DeployableArtifact,
    EnvironmentPolicy,
    EvidenceKind,
    EvidenceOutcome,
    GateEvidence,
    GatePhase,
    GateRequirement,
    ObservationEvidence,
    ObservationPolicy,
    PromotionEvidence,
    PromotionRequest,
    RollbackPoint,
    SignedReleaseReference,
)

NOW = datetime(2026, 9, 2, 8, 0, tzinfo=UTC)


class FixedClock:
    def __init__(self) -> None:
        self.current = NOW

    def now(self) -> datetime:
        value = self.current
        self.current += timedelta(seconds=1)
        return value


class SequenceIds:
    def __init__(self) -> None:
        self.value = 0

    def new_id(self, prefix: str) -> str:
        self.value += 1
        return f"{prefix}-{self.value}"


def make_artifacts() -> tuple[DeployableArtifact, ...]:
    return (
        DeployableArtifact(
            artifact_id="supervisor",
            immutable_ref="oci://registry.example/supervisor@sha256:" + "1" * 64,
            digest=f"sha256:{'1' * 64}",
            media_type="application/vnd.oci.image.manifest.v1+json",
        ),
        DeployableArtifact(
            artifact_id="specialist",
            immutable_ref="oci://registry.example/specialist@sha256:" + "2" * 64,
            digest=f"sha256:{'2' * 64}",
            media_type="application/vnd.oci.image.manifest.v1+json",
        ),
    )


def make_release(
    *,
    deployable_artifacts: tuple[DeployableArtifact, ...] = (),
) -> SignedReleaseReference:
    return SignedReleaseReference(
        release_id="release-42",
        manifest_uri="s3://evidence/releases/release-42.json",
        manifest_digest=f"sha256:{'a' * 64}",
        artifact_digest=f"sha256:{'b' * 64}",
        signature_ref="arn:aws:signer:region:account:signing-job/job-42",
        signer_ref="arn:aws:signer:region:account:/signing-profiles/profile",
        source_revision="abcdef123456",
        deployable_artifacts=deployable_artifacts,
    )


def make_request() -> PromotionRequest:
    return PromotionRequest(
        promotion_id="promotion-42",
        release=make_release(),
        source_environment="staging",
        target_environment="production",
        requested_by="principal:release-manager",
        correlation_id="trace-42",
    )


def make_policy(
    *,
    gates: tuple[GateRequirement, ...] | None = None,
    require_rollback_point: bool = True,
    duration_seconds: int = 300,
    minimum_samples: int = 3,
    maximum_failed_samples: int = 0,
    artifact_binding_mode: ArtifactBindingMode = ArtifactBindingMode.RELEASE_ID,
) -> EnvironmentPolicy:
    if gates is None:
        gates = (
            GateRequirement(name="evaluation", phase=GatePhase.PRE_DEPLOY),
            GateRequirement(name="health", phase=GatePhase.POST_DEPLOY),
            GateRequirement(name="approval", phase=GatePhase.PRE_PROMOTION),
        )
    return EnvironmentPolicy(
        policy_id="production-promotion",
        version="v1",
        environment="production",
        allowed_source_environments=frozenset({"staging"}),
        gates=gates,
        observation=ObservationPolicy(
            duration_seconds=duration_seconds,
            minimum_samples=minimum_samples,
            maximum_failed_samples=maximum_failed_samples,
        ),
        require_rollback_point=require_rollback_point,
        artifact_binding_mode=artifact_binding_mode,
    )


def make_evidence(
    kind: EvidenceKind,
    *,
    outcome: EvidenceOutcome = EvidenceOutcome.PASSED,
    evidence_id: str | None = None,
    summary: str = "control passed",
) -> PromotionEvidence:
    return PromotionEvidence(
        evidence_id=evidence_id or f"{kind.value}-evidence",
        kind=kind,
        outcome=outcome,
        summary=summary,
        produced_by="test",
        observed_at=NOW,
    )


def make_gate_evidence(
    requirement: GateRequirement,
    *,
    outcome: EvidenceOutcome = EvidenceOutcome.PASSED,
    gate_name: str | None = None,
    phase: GatePhase | None = None,
) -> GateEvidence:
    return GateEvidence(
        evidence_id=f"gate-{requirement.name}",
        outcome=outcome,
        summary=f"{requirement.name} {outcome.value}",
        produced_by="test-gates",
        observed_at=NOW,
        gate_name=gate_name or requirement.name,
        phase=phase or requirement.phase,
    )


def make_candidate(
    *,
    release_id: str = "release-42",
    environment: str = "production",
    applied_artifacts: tuple[DeployableArtifact, ...] = (),
) -> CandidateDeployment:
    return CandidateDeployment(
        candidate_id="candidate-42",
        release_id=release_id,
        environment=environment,
        deployment_ref="agentcore://runtime/candidate-42",
        component_refs={"runtime": "runtime:v42", "gateway": "gateway-target:v42"},
        applied_artifacts=applied_artifacts,
        deployed_at=NOW,
    )


def make_rollback_point(*, environment: str = "production") -> RollbackPoint:
    return RollbackPoint(
        rollback_id="rollback-41",
        environment=environment,
        previous_release_id="release-41",
        resource_refs={"runtime": "runtime:v41", "gateway": "gateway-target:v41"},
        captured_at=NOW,
    )


def make_observation(
    *,
    outcome: EvidenceOutcome = EvidenceOutcome.PASSED,
    sample_count: int = 3,
    failed_samples: int = 0,
    duration_seconds: int = 300,
) -> ObservationEvidence:
    return ObservationEvidence(
        evidence_id="observation-evidence",
        outcome=outcome,
        summary="candidate observation completed",
        produced_by="test-observer",
        observed_at=NOW + timedelta(seconds=duration_seconds),
        sample_count=sample_count,
        passed_samples=sample_count - failed_samples,
        failed_samples=failed_samples,
        window_started_at=NOW,
        window_ended_at=NOW + timedelta(seconds=duration_seconds),
    )
