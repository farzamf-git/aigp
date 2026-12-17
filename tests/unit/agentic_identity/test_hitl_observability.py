import pytest

from agentic_harness.shared.identity import (
    IdentityContext,
    IdentityEvidenceProvider,
    PrincipalIdentity,
    PrincipalType,
)
from agentic_harness.shared.identity.errors import AuthorizationDenied
from agentic_harness.shared.identity.hitl import (
    build_human_approval,
    digest_rationale,
    require_human_reviewer,
)
from agentic_harness.shared.identity.observability import validate_metric_dimensions


def _human(key="reviewer-1", strength="mfa"):
    return IdentityContext(
        principal=PrincipalIdentity(
            principal_type=PrincipalType.HUMAN,
            subject_key=key,
            auth_strength=strength,
        )
    )


def test_human_review_requires_human_step_up_and_separation_of_duties():
    with pytest.raises(AuthorizationDenied, match="identity_missing"):
        require_human_reviewer(None)
    service = IdentityContext(
        principal=PrincipalIdentity(
            principal_type=PrincipalType.SERVICE,
            subject_key="service-1",
        )
    )
    with pytest.raises(AuthorizationDenied, match="human_reviewer_required"):
        require_human_reviewer(service)
    with pytest.raises(AuthorizationDenied, match="separation_of_duties"):
        require_human_reviewer(_human(), submitter_key="reviewer-1")
    with pytest.raises(AuthorizationDenied, match="step_up"):
        require_human_reviewer(_human(strength="password"), minimum_auth_strength="mfa")


def test_human_approval_has_digests_not_rationale_or_token():
    approval = build_human_approval(
        identity=_human(),
        review_id="review-1",
        outcome="APPROVED",
        rationale="Sensitive explanation",
        expected_application_version=3,
        expected_review_version=1,
        idempotency_key="idempotency-123",
        authorization_decision_id="decision-1",
    )
    dumped = approval.model_dump_json()
    assert "Sensitive explanation" not in dumped
    assert approval.rationale_digest == digest_rationale("Sensitive explanation")
    assert approval.reviewer_key == "reviewer-1"


def test_identity_log_fields_keep_linkable_user_key_out_of_operational_logs():
    provider = IdentityEvidenceProvider()
    fields = provider.flat_fields(provider.context(_human()))
    assert fields["identity_principal_type"] == "human"
    assert "identity_principal_key" not in fields
    assert "identity_tenant_id" not in fields
    assert "token" not in " ".join(fields)


def test_metric_dimensions_reject_identity_cardinality():
    assert validate_metric_dimensions({"action": "read", "outcome": "DENY"}) == {
        "action": "read",
        "outcome": "DENY",
    }
    for key in ("user_id", "job_id", "principal_key", "runtime_arn"):
        with pytest.raises(ValueError):
            validate_metric_dimensions({key: "value"})
