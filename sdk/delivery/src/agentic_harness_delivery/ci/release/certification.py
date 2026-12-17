"""Build exact, provider-neutral certification-suite evidence and Build's generic CI worker."""

from __future__ import annotations

import base64
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Protocol

from agentic_harness.core.control_catalog import CiCdBaseline, CiGate
from agentic_harness.shared.config.canonical import content_digest
from agentic_harness_delivery.ci.contracts.certification import (
    CertificationSuiteEvidence,
    CertificationSuitePolicy,
    evaluation_evidence_digest,
)
from agentic_harness_delivery.ci.contracts.evidence import (
    ArtifactEvidence,
    CheckEvidence,
    CheckStatus,
    CICheck,
    EvaluationEvidence,
)
from agentic_harness_delivery.ci.contracts.releases import ReleaseCandidate, ReleaseGatePolicy
from agentic_harness_delivery.ci.release.candidates import (
    ReleaseCandidateBlocked,
    produce_release_candidate,
)

EVIDENCE_MISSING = "EVIDENCE_MISSING"
EVIDENCE_FAILED = "EVIDENCE_FAILED"


def certify_suite(
    *,
    policy: CertificationSuitePolicy,
    harness_plan_digest: str,
    workload_adoption_digest: str,
    source_fingerprint: str,
    evaluation: EvaluationEvidence,
) -> CertificationSuiteEvidence:
    """Require exact suite inputs and return evidence suitable for signing."""

    if not evaluation.passed:
        raise ValueError("certification suite requires passing evaluation evidence")
    evidence = CertificationSuiteEvidence(
        policy_id=policy.policy_id,
        harness_plan_digest=harness_plan_digest,
        workload_adoption_digest=workload_adoption_digest,
        source_fingerprint=source_fingerprint,
        evaluation_evidence_digest=evaluation_evidence_digest(evaluation),
    )
    evidence.require_policy(policy)
    return evidence


class CertificationRefused(ReleaseCandidateBlocked):
    """The generic CI worker refused a candidate; ``code`` is the typed refusal."""

    def __init__(self, code: str, reasons: Iterable[str]) -> None:
        self.code = code
        super().__init__(reasons)


class CandidateSigner(Protocol):
    """Signs a candidate payload digest: KMS ``Sign`` in AWS, a fake in tests."""

    @property
    def signer_ref(self) -> str: ...

    def sign(self, digest: bytes) -> bytes: ...


@dataclass(frozen=True)
class SignedCandidate:
    candidate: ReleaseCandidate
    payload_digest: str  # content_digest of the candidate, results included
    signer_ref: str
    signature: str  # base64


def gate_check_id(gate: CiGate) -> str:
    return f"gate:{gate.value}"


def evaluation_check_id(profile_ref: str) -> str:
    return f"evaluation:{profile_ref}"


@dataclass(frozen=True)
class GenericCertifier:
    """Build's CI: runs the resolved CI baseline and Control's evaluations for any use case.

    ``baseline`` is the resolved one (hub steps plus the spoke's added or
    tightened steps). ``control_evaluation_refs`` is Control's mandatory set; a
    Builder may add evaluations but never removes one of these. Agents and MCP
    server candidates take the same path; the artifact ``kind`` tells them apart.
    """

    baseline: CiCdBaseline
    control_evaluation_refs: tuple[str, ...]
    signer: CandidateSigner

    def required_evaluations(self, builder_evaluation_refs: Iterable[str] = ()) -> tuple[str, ...]:
        return tuple(dict.fromkeys((*self.control_evaluation_refs, *builder_evaluation_refs)))

    def certify(
        self,
        *,
        candidate_id: str,
        source_revision: str,
        policy_id: str,
        artifacts: Iterable[ArtifactEvidence],
        gate_evidence: Iterable[CheckEvidence],
        evaluations: Mapping[str, EvaluationEvidence],
        builder_evaluation_refs: Iterable[str] = (),
    ) -> SignedCandidate:
        """Return a signed candidate only when every baseline step and required evaluation ran and passed."""

        required = self.required_evaluations(builder_evaluation_refs)
        supplied = tuple(gate_evidence)
        by_id = {item.check_id: item for item in supplied}
        missing: list[str] = []
        failed: list[str] = []
        steps = tuple(gate for gate in self.baseline.ci_required_gates if gate is not CiGate.EVALUATIONS)
        for gate in steps:
            item = by_id.get(gate_check_id(gate))
            if item is None or item.status is CheckStatus.SKIPPED:
                missing.append(f"CI baseline step {gate.value!r} did not run")
            elif not item.passed:
                failed.append(f"CI baseline step {gate.value!r} did not pass")
        for ref in required:
            evidence = evaluations.get(ref)
            if evidence is None or evidence.status is CheckStatus.SKIPPED:
                missing.append(f"required evaluation {ref!r} did not run")
            elif not evidence.passed:
                failed.append(f"required evaluation {ref!r} did not pass")
        if not required:
            missing.append("no evaluation is required, so no real evaluation result exists")
        if missing:
            raise CertificationRefused(EVIDENCE_MISSING, missing)
        if failed:
            raise CertificationRefused(EVIDENCE_FAILED, failed)

        run = [evaluations[ref] for ref in required]
        total = sum(item.total_evaluations for item in run)
        aggregate = EvaluationEvidence(
            suite=f"{policy_id}:evaluations",
            status=CheckStatus.PASSED,
            total_runs=sum(item.total_runs for item in run),
            passed_runs=sum(item.passed_runs for item in run),
            total_evaluations=total,
            passed_evaluations=sum(item.passed_evaluations for item in run),
            mean_score=sum(item.mean_score * item.total_evaluations for item in run) / total,
        )
        eval_checks = tuple(
            CheckEvidence(
                check_id=evaluation_check_id(ref),
                status=item.status,
                summary=f"{item.passed_evaluations}/{item.total_evaluations} evaluations passed",
            )
            for ref, item in zip(required, run, strict=True)
        )
        policy = ReleaseGatePolicy(
            policy_id=policy_id,
            checks=(
                *(CICheck(check_id=gate_check_id(g), description=f"CI baseline step {g.value}") for g in steps),
                *(CICheck(check_id=evaluation_check_id(ref), description="Required evaluation") for ref in required),
            ),
        )
        candidate = produce_release_candidate(
            candidate_id=candidate_id,
            source_revision=source_revision,
            policy=policy,
            artifacts=artifacts,
            checks=(*supplied, *eval_checks),
            evaluation=aggregate,
        )
        payload_digest = content_digest(candidate)
        signature = self.signer.sign(bytes.fromhex(payload_digest.removeprefix("sha256:")))
        return SignedCandidate(
            candidate=candidate,
            payload_digest=payload_digest,
            signer_ref=self.signer.signer_ref,
            signature=base64.b64encode(signature).decode(),
        )


__all__ = [
    "EVIDENCE_FAILED",
    "EVIDENCE_MISSING",
    "CandidateSigner",
    "CertificationRefused",
    "GenericCertifier",
    "SignedCandidate",
    "certify_suite",
    "evaluation_check_id",
    "evaluation_evidence_digest",
    "gate_check_id",
]
