from agentic_harness.governance.finops import allocation_from_identity_evidence
from agentic_harness.shared.observability import IdentityEvidence


def test_identity_evidence_maps_to_finops_ownership():
    allocation = allocation_from_identity_evidence(
        IdentityEvidence(
            principal_ref="hmac-sha256:" + "a" * 64,
            job_ref="job-ref",
            agent_ref="agent-ref",
            workload_ref="workload-ref",
            target_ref="target-ref",
        ),
        application="sample-app",
        environment="test",
        use_case="document-processing",
    )
    assert allocation.workflow_ref == "job-ref"
    assert allocation.target_ref == "target-ref"
