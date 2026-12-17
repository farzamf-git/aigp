"""Reusable CI quality gates for agent systems.

``agentic_harness_delivery.ci`` drives an evaluation *suite* as a CI gate: it takes completed
evaluation runs, turns them into CI-consumable reports and a process exit code,
and can normalize the passing suite into immutable evaluation evidence. It also
defines vendor-neutral check, artifact, policy, and release-candidate models. A
release candidate can be produced only when evaluation evidence and every
required workload check pass.

Suite aggregation and the regression gate live in
``agentic_harness.governance.evaluation`` (``run_suite`` / ``SuiteResult``);
``agentic_harness_delivery.ci`` adds CI-format reporting and release
eligibility. Managed evaluation job APIs remain owned by Evaluation rather
than being re-exported through Delivery. The provider-neutral core imports no
application code or cloud SDK. Optional provider adapters remain under
explicit ``integrations`` modules.
"""

from agentic_harness_delivery.ci.contracts import (
    ArtifactEvidence,
    CertificationSuiteEvidence,
    CertificationSuitePolicy,
    CheckEvidence,
    CheckStatus,
    CICheck,
    EvaluationEvidence,
    EvidenceAttribute,
    ReleaseCandidate,
    ReleaseGatePolicy,
)
from agentic_harness_delivery.ci.evidence import (
    ReleaseEvidenceWorkspace,
    adoption_gate_evidence,
    publish_release_candidate_evidence,
    release_candidate_evidence,
    render_suite_json,
    render_suite_junit,
    render_suite_markdown,
)
from agentic_harness_delivery.ci.execution.credentials import (
    CredentialEnvironmentPolicy,
    isolated_environment,
)
from agentic_harness_delivery.ci.execution.models import CommandExecution
from agentic_harness_delivery.ci.execution.runner import (
    profile_result_from_json,
    run_profile,
    subprocess_executor,
    write_profile_result,
)
from agentic_harness_delivery.ci.gates import (
    JSON_FILENAME,
    JUNIT_FILENAME,
    MARKDOWN_FILENAME,
    AdoptionConformancePolicy,
    AppliedVulnerabilityException,
    ArtifactSourceAttestation,
    DependencyDirectionPolicy,
    DependencyEdge,
    DependencySnapshot,
    RedactionConformancePolicy,
    VulnerabilityException,
    VulnerabilityPolicy,
    apply_vulnerability_exceptions,
    bind_artifact_source_attestations,
    dependency_direction_gate,
    enforce_vulnerability_policy,
    evidence_redaction_gate,
    evidence_schema_gate,
    full_adoption_gate,
    gate_exit_code,
    run_gate,
    write_reports,
)
from agentic_harness_delivery.ci.profiles import (
    CIControl,
    CIProfile,
    CIProfileResult,
    CommandCheck,
    CredentialMode,
)
from agentic_harness_delivery.ci.release import (
    EVIDENCE_MISSING,
    CertificationRefused,
    GenericCertifier,
    ReleaseCandidateBlocked,
    ReleaseStandard,
    certify_suite,
    evaluation_evidence_digest,
    evaluation_evidence_from_suite,
    produce_release_candidate,
)

__all__ = [
    "AdoptionConformancePolicy",
    "AppliedVulnerabilityException",
    "ArtifactSourceAttestation",
    "ArtifactEvidence",
    "CertificationRefused",
    "CertificationSuiteEvidence",
    "CertificationSuitePolicy",
    "CICheck",
    "CheckEvidence",
    "CheckStatus",
    "EVIDENCE_MISSING",
    "EvaluationEvidence",
    "GenericCertifier",
    "EvidenceAttribute",
    "JSON_FILENAME",
    "JUNIT_FILENAME",
    "MARKDOWN_FILENAME",
    "ReleaseCandidate",
    "ReleaseCandidateBlocked",
    "ReleaseGatePolicy",
    "ReleaseEvidenceWorkspace",
    "certify_suite",
    "evaluation_evidence_digest",
    "evaluation_evidence_from_suite",
    "gate_exit_code",
    "produce_release_candidate",
    "render_suite_json",
    "render_suite_junit",
    "render_suite_markdown",
    "run_gate",
    "write_reports",
    "CIControl",
    "CIProfile",
    "CIProfileResult",
    "CommandCheck",
    "CommandExecution",
    "CredentialEnvironmentPolicy",
    "CredentialMode",
    "DependencyDirectionPolicy",
    "DependencyEdge",
    "DependencySnapshot",
    "ReleaseStandard",
    "RedactionConformancePolicy",
    "VulnerabilityPolicy",
    "VulnerabilityException",
    "adoption_gate_evidence",
    "apply_vulnerability_exceptions",
    "bind_artifact_source_attestations",
    "dependency_direction_gate",
    "enforce_vulnerability_policy",
    "evidence_redaction_gate",
    "evidence_schema_gate",
    "full_adoption_gate",
    "isolated_environment",
    "profile_result_from_json",
    "publish_release_candidate_evidence",
    "release_candidate_evidence",
    "run_profile",
    "subprocess_executor",
    "write_profile_result",
]
