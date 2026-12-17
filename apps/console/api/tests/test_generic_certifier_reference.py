"""BLD-2 Isolated rung: GenericCertifier on the onboarding agent's starting image (system:reference), with fakes."""

import hashlib

import pytest

from agentic_harness.core import ControlProfileManifest
from agentic_harness.core.control_catalog import CiCdBaseline, CiGate
from agentic_harness_delivery.ci import (
    EVIDENCE_MISSING,
    ArtifactEvidence,
    CertificationRefused,
    CheckEvidence,
    CheckStatus,
    GenericCertifier,
    evaluation_evidence_from_suite,
)
from agentic_harness_delivery.ci.release.certification import gate_check_id
from agentic_harness_testing.deployment_contracts import (
    InfrastructureReferenceGraph,
    ReferenceConsumer,
    ReferenceProducer,
    validate_reference_graph,
)
from aigp_console_api.contracts import AgenticSystemManifest
from aigp_console_api.providers.aws.reference import adoption_factory, evaluate_reference


class FakeKmsSigner:
    signer_ref = "kms:fake-release-key"

    def __init__(self) -> None:
        self.digests: list[bytes] = []

    def sign(self, digest: bytes) -> bytes:
        self.digests.append(digest)
        return hashlib.sha256(b"fake:" + digest).digest()


BASELINE = CiCdBaseline(
    ci_required_gates=(CiGate.CONFIG, CiGate.CONTRACTS, CiGate.EVALUATIONS),
    cd_stages=("dev", "test", "prod"), flow_steps=("preflight", "apply", "read_back"),
    promotion_approval_required=True, rollback_rule_ref="rollback:reference@1", retirement_rule_ref="retirement:reference@1",
)


def _reference():
    factory = adoption_factory()
    profile = ControlProfileManifest.model_validate(factory["control_profiles"][0])
    system = AgenticSystemManifest.model_validate(factory["systems"][0])
    return profile, system


def _gates():
    graph = InfrastructureReferenceGraph(
        producers=(ReferenceProducer(owner="reference", key="reference.marker"),),
        consumers=(ReferenceConsumer(owner="verification", key="reference.marker"),))
    contract = validate_reference_graph(graph)
    return (
        CheckEvidence(check_id=gate_check_id(CiGate.CONFIG), status=CheckStatus.PASSED, summary="manifest validated"),
        CheckEvidence(check_id=gate_check_id(CiGate.CONTRACTS),
                      status=CheckStatus.PASSED if contract.passed else CheckStatus.FAILED, summary="reference graph"),
    )


def _run(evaluations):
    profile, system = _reference()
    signer = FakeKmsSigner()
    certifier = GenericCertifier(baseline=BASELINE, control_evaluation_refs=profile.evaluation_profile_refs, signer=signer)
    signed = certifier.certify(
        candidate_id="candidate-reference", source_revision="commit:reference", policy_id=profile.ci_profile_ref,
        artifacts=(ArtifactEvidence(artifact_id="reference-deployable", kind="manifest",
                                    digest=system.digest.removeprefix("sha256:")),),
        gate_evidence=_gates(), evaluations=evaluations, builder_evaluation_refs=system.evaluation_profile_refs)
    return signed, signer


def test_reference_image_certifies_with_its_real_evaluation_results() -> None:
    suite = evaluate_reference()  # really runs the starting image's digest agent over its dataset
    profile, _ = _reference()
    signed, signer = _run({ref: evaluation_evidence_from_suite(suite) for ref in profile.evaluation_profile_refs})
    assert signed.candidate.evaluation.total_evaluations == suite.summary.total_evaluations
    assert signer.digests == [bytes.fromhex(signed.payload_digest.removeprefix("sha256:"))]


def test_reference_image_without_its_evaluation_is_refused() -> None:
    with pytest.raises(CertificationRefused) as refused:
        _run({})
    assert refused.value.code == EVIDENCE_MISSING
