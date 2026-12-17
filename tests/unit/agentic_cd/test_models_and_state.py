from __future__ import annotations

from datetime import timedelta

import pytest
from pydantic import ValidationError

from agentic_harness_delivery.cd import (
    ALLOWED_TRANSITIONS,
    CandidateDeployment,
    CertificationSuiteBinding,
    DeployableArtifact,
    EnvironmentPolicy,
    GatePhase,
    GateRequirement,
    InvalidStateTransition,
    ObservationEvidence,
    PromotionRequest,
    PromotionState,
    SignedReleaseReference,
    VerificationContract,
    VerificationScope,
    is_terminal,
    require_transition,
)
from agentic_harness_delivery.cd.profiles import BaseCdConfig
from tests.unit.agentic_cd.conftest import (
    NOW,
    make_artifacts,
    make_candidate,
    make_observation,
    make_policy,
    make_release,
    make_request,
)


def test_signed_release_requires_sha256_digests() -> None:
    values = make_release().model_dump()
    values["artifact_digest"] = "latest"

    with pytest.raises(ValidationError, match="artifact_digest"):
        SignedReleaseReference.model_validate(values)


def test_release_and_candidate_reject_duplicate_artifact_ids() -> None:
    artifact = make_artifacts()[0]
    with pytest.raises(ValidationError, match="deployable artifact IDs must be unique"):
        make_release(deployable_artifacts=(artifact, artifact))

    candidate_values = make_candidate().model_dump()
    candidate_values["applied_artifacts"] = (artifact, artifact)
    with pytest.raises(ValidationError, match="applied artifact IDs must be unique"):
        CandidateDeployment.model_validate(candidate_values)


def test_deployable_artifact_requires_sha256_digest() -> None:
    values = make_artifacts()[0].model_dump()
    values["digest"] = "mutable"

    with pytest.raises(ValidationError, match="digest"):
        DeployableArtifact.model_validate(values)


def test_verification_contract_derives_exact_claims_from_scope() -> None:
    full = VerificationContract.for_scope(VerificationScope.FULL)
    release_pointer = VerificationContract.for_scope("RELEASE_POINTER")

    assert full.require_exact_applied_artifact_binding is True
    assert full.require_workload_alarm_verification is True
    assert release_pointer.require_exact_applied_artifact_binding is False
    assert release_pointer.require_workload_alarm_verification is False


def test_verification_contract_rejects_claims_outside_scope() -> None:
    with pytest.raises(ValidationError, match="must exactly match"):
        VerificationContract(
            scope=VerificationScope.RELEASE_POINTER,
            require_exact_applied_artifact_binding=True,
            require_workload_alarm_verification=False,
        )


def test_cd_profile_is_the_single_scope_to_claim_authority() -> None:
    config = BaseCdConfig()

    assert config.verification_scope is VerificationScope.FULL
    assert config.resolve_verification_contract("RELEASE_POINTER") == (
        VerificationContract.for_scope(VerificationScope.RELEASE_POINTER)
    )

    with pytest.raises(ValidationError, match="full verification requires exact"):
        BaseCdConfig(require_exact_artifact_binding=False)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("harness_plan_digest", "latest"),
        ("workload_adoption_digest", "ABC"),
        ("evaluation_evidence_digest", "0" * 31),
        ("source_fingerprint", "sha256:" + "0" * 64),
        ("release_artifact_digest", "sha512:" + "0" * 64),
    ],
)
def test_certification_suite_requires_canonical_sha256_bindings(
    field: str,
    value: str,
) -> None:
    values = {
        "harness_plan_digest": "1" * 64,
        "workload_adoption_digest": "2" * 64,
        "evaluation_evidence_digest": "3" * 64,
        "source_revision": "abcdef123456",
        "source_fingerprint": "4" * 64,
        "release_artifact_digest": f"sha256:{'6' * 64}",
    }
    values[field] = value

    with pytest.raises(ValidationError, match=field):
        CertificationSuiteBinding.model_validate(values)


def test_environment_policy_rejects_duplicate_gate_in_same_phase() -> None:
    gate = GateRequirement(name="evaluation", phase=GatePhase.PRE_DEPLOY)

    with pytest.raises(ValidationError, match="unique within each phase"):
        make_policy(gates=(gate, gate))


def test_environment_policy_allows_same_gate_name_in_different_phases() -> None:
    policy = make_policy(
        gates=(
            GateRequirement(name="evaluation", phase=GatePhase.PRE_DEPLOY),
            GateRequirement(name="evaluation", phase=GatePhase.POST_DEPLOY),
        )
    )

    assert len(policy.gates) == 2


def test_environment_policy_requires_an_allowed_source() -> None:
    values = make_policy().model_dump()
    values["allowed_source_environments"] = []

    with pytest.raises(ValidationError, match="at least 1"):
        EnvironmentPolicy.model_validate(values)


def test_request_rejects_same_source_and_target() -> None:
    values = make_request().model_dump()
    values["source_environment"] = "production"

    with pytest.raises(ValidationError, match="must differ"):
        PromotionRequest.model_validate(values)


def test_observation_evidence_requires_consistent_sample_totals() -> None:
    values = make_observation().model_dump()
    values["passed_samples"] = 1

    with pytest.raises(ValidationError, match="must equal sample_count"):
        ObservationEvidence.model_validate(values)


def test_observation_window_cannot_end_before_it_starts() -> None:
    values = make_observation().model_dump()
    values["window_ended_at"] = NOW - timedelta(seconds=1)

    with pytest.raises(ValidationError, match="cannot end before"):
        ObservationEvidence.model_validate(values)


def test_models_are_frozen() -> None:
    request = make_request()

    with pytest.raises(ValidationError, match="frozen"):
        request.target_environment = "dev"  # type: ignore[misc]


def test_state_machine_accepts_declared_transition() -> None:
    require_transition(PromotionState.REQUESTED, PromotionState.RELEASE_VERIFIED)


def test_state_machine_rejects_shortcut_to_success() -> None:
    with pytest.raises(InvalidStateTransition, match="requested to succeeded"):
        require_transition(PromotionState.REQUESTED, PromotionState.SUCCEEDED)


@pytest.mark.parametrize(
    "state",
    [
        PromotionState.SUCCEEDED,
        PromotionState.FAILED,
        PromotionState.ROLLED_BACK,
        PromotionState.ROLLBACK_FAILED,
    ],
)
def test_terminal_states_have_no_outgoing_transitions(state: PromotionState) -> None:
    assert is_terminal(state)
    assert ALLOWED_TRANSITIONS[state] == frozenset()


def test_nonterminal_state_is_not_terminal() -> None:
    assert not is_terminal(PromotionState.OBSERVING)


def test_transition_table_covers_every_state() -> None:
    assert set(ALLOWED_TRANSITIONS) == set(PromotionState)
