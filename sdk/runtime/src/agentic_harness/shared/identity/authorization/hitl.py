"""Reusable reviewer-identity authorization and approval evidence helpers."""

from __future__ import annotations

import hashlib

from agentic_harness.shared.identity.audit.models import HumanApproval
from agentic_harness.shared.identity.authentication.models import PrincipalType
from agentic_harness.shared.identity.context import IdentityContext
from agentic_harness.shared.identity.errors import AuthorizationDenied


def digest_rationale(rationale: str) -> str:
    """Hash rationale for immutable evidence without copying free text into audit."""
    return hashlib.sha256(rationale.encode("utf-8")).hexdigest()


def require_human_reviewer(
    identity: IdentityContext | None,
    *,
    submitter_key: str | None = None,
    require_separation_of_duties: bool = True,
    minimum_auth_strength: str | None = None,
) -> str:
    """Return reviewer key or fail before a consequential decision."""
    if identity is None or identity.principal is None:
        raise AuthorizationDenied("reviewer_identity_missing")
    principal = identity.principal
    if principal.principal_type != PrincipalType.HUMAN:
        raise AuthorizationDenied("human_reviewer_required")
    if require_separation_of_duties and submitter_key == principal.subject_key:
        raise AuthorizationDenied("separation_of_duties_denied")
    if minimum_auth_strength and principal.auth_strength != minimum_auth_strength:
        raise AuthorizationDenied("reviewer_step_up_required")
    return principal.subject_key


def build_human_approval(
    *,
    identity: IdentityContext,
    review_id: str,
    outcome: str,
    rationale: str,
    expected_application_version: int,
    expected_review_version: int,
    idempotency_key: str,
    authorization_decision_id: str,
    assignment_decision_id: str | None = None,
    separation_of_duties_decision_id: str | None = None,
) -> HumanApproval:
    reviewer_key = require_human_reviewer(identity, require_separation_of_duties=False)
    return HumanApproval(
        review_id=review_id,
        reviewer_key=reviewer_key,
        outcome=outcome,
        expected_application_version=expected_application_version,
        expected_review_version=expected_review_version,
        idempotency_key_hash=hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest(),
        rationale_digest=digest_rationale(rationale),
        auth_strength=identity.principal.auth_strength if identity.principal else None,
        authorization_decision_id=authorization_decision_id,
        assignment_decision_id=assignment_decision_id,
        separation_of_duties_decision_id=separation_of_duties_decision_id,
    )
