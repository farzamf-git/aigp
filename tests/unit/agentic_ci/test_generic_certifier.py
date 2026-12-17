"""BLD-2: the generic CI worker runs the resolved CI baseline and Control's evaluations, honestly."""

import base64
import hashlib

import pytest

from agentic_harness.core.control_catalog import CiCdBaseline, CiGate
from agentic_harness.shared.config.canonical import content_digest
from agentic_harness_delivery.ci import (
    EVIDENCE_MISSING,
    ArtifactEvidence,
    CertificationRefused,
    CheckEvidence,
    CheckStatus,
    EvaluationEvidence,
    GenericCertifier,
)
from agentic_harness_delivery.ci.release.certification import EVIDENCE_FAILED, gate_check_id

CONTROL_EVAL = "evaluation:control@1"


class FakeSigner:
    signer_ref = "kms:fake"

    def sign(self, digest: bytes) -> bytes:
        return hashlib.sha256(b"fake-key:" + digest).digest()


def _baseline(*gates: CiGate) -> CiCdBaseline:
    return CiCdBaseline(
        ci_required_gates=gates or (CiGate.TESTS, CiGate.SECURITY, CiGate.EVALUATIONS),
        cd_stages=("dev", "test", "prod"),
        flow_steps=("preflight", "apply", "read_back"),
        promotion_approval_required=True,
        rollback_rule_ref="rollback:default@1",
        retirement_rule_ref="retirement:default@1",
    )


def _passed(gate: CiGate) -> CheckEvidence:
    return CheckEvidence(check_id=gate_check_id(gate), status=CheckStatus.PASSED, summary="ran")


def _evaluation(*, passing: bool = True) -> EvaluationEvidence:
    return EvaluationEvidence(
        suite="suite",
        status=CheckStatus.PASSED if passing else CheckStatus.FAILED,
        total_runs=2,
        passed_runs=2 if passing else 1,
        total_evaluations=4,
        passed_evaluations=4 if passing else 3,
        mean_score=1.0 if passing else 0.75,
    )


def _certify(certifier: GenericCertifier, *, kind: str = "agent", gates=None, evaluations=None, builder=()):
    return certifier.certify(
        candidate_id="candidate-1",
        source_revision="commit:abc",
        policy_id="ci:generic@1",
        artifacts=(ArtifactEvidence(artifact_id="artifact", kind=kind, digest="b" * 64),),
        gate_evidence=gates if gates is not None else (_passed(CiGate.TESTS), _passed(CiGate.SECURITY)),
        evaluations=evaluations if evaluations is not None else {CONTROL_EVAL: _evaluation()},
        builder_evaluation_refs=builder,
    )


@pytest.fixture
def certifier() -> GenericCertifier:
    return GenericCertifier(baseline=_baseline(), control_evaluation_refs=(CONTROL_EVAL,), signer=FakeSigner())


@pytest.mark.parametrize("kind", ["agent", "mcp-server"])
def test_signed_candidate_carries_the_real_results(certifier, kind) -> None:
    signed = _certify(certifier, kind=kind)
    assert signed.candidate.evaluation.total_evaluations == 4
    assert {item.check_id for item in signed.candidate.checks} == {"gate:tests", "gate:security", f"evaluation:{CONTROL_EVAL}"}
    assert signed.payload_digest == content_digest(signed.candidate)
    expected = FakeSigner().sign(bytes.fromhex(signed.payload_digest.removeprefix("sha256:")))
    assert base64.b64decode(signed.signature) == expected and signed.signer_ref == "kms:fake"


def test_required_evaluation_that_did_not_run_is_refused(certifier) -> None:
    with pytest.raises(CertificationRefused) as refused:
        _certify(certifier, evaluations={})
    assert refused.value.code == EVIDENCE_MISSING
    skipped = _evaluation(passing=False).model_copy(update={"status": CheckStatus.SKIPPED})
    with pytest.raises(CertificationRefused, match="did not run"):
        _certify(certifier, evaluations={CONTROL_EVAL: skipped})


def test_failed_evaluation_is_refused_as_failed_not_missing(certifier) -> None:
    with pytest.raises(CertificationRefused) as refused:
        _certify(certifier, evaluations={CONTROL_EVAL: _evaluation(passing=False)})
    assert refused.value.code == EVIDENCE_FAILED


@pytest.mark.parametrize("gate", [CiGate.TESTS, CiGate.SECURITY, CiGate.IAM_ANALYSIS])
def test_skipping_a_resolved_baseline_step_is_refused(gate) -> None:
    # The resolved baseline includes a spoke-added step (IAM analysis) on top of the hub's.
    certifier = GenericCertifier(
        baseline=_baseline(CiGate.TESTS, CiGate.SECURITY, CiGate.IAM_ANALYSIS, CiGate.EVALUATIONS),
        control_evaluation_refs=(CONTROL_EVAL,),
        signer=FakeSigner(),
    )
    ran = tuple(_passed(item) for item in (CiGate.TESTS, CiGate.SECURITY, CiGate.IAM_ANALYSIS) if item is not gate)
    with pytest.raises(CertificationRefused) as refused:
        _certify(certifier, gates=ran)
    assert refused.value.code == EVIDENCE_MISSING and gate.value in str(refused.value)


def test_builder_cannot_empty_the_control_set(certifier) -> None:
    # The Builder names only its own evaluation; Control's still runs and is still required.
    builder = "evaluation:builder@1"
    assert certifier.required_evaluations(()) == (CONTROL_EVAL,)
    assert certifier.required_evaluations((builder,)) == (CONTROL_EVAL, builder)
    with pytest.raises(CertificationRefused, match=CONTROL_EVAL):
        _certify(certifier, evaluations={builder: _evaluation()}, builder=(builder,))


def test_no_evaluation_at_all_is_never_a_pass() -> None:
    certifier = GenericCertifier(baseline=_baseline(CiGate.TESTS), control_evaluation_refs=(), signer=FakeSigner())
    with pytest.raises(CertificationRefused) as refused:
        _certify(certifier, gates=(_passed(CiGate.TESTS),), evaluations={})
    assert refused.value.code == EVIDENCE_MISSING
