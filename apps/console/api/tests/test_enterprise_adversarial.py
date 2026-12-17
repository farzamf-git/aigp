"""Enterprise gates must survive direct requests and edited configuration."""
from dataclasses import replace
from datetime import timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from agentic_harness.shared.identity import PrincipalIdentity, PrincipalType
from aigp_console_api.adoption import apply_adoption_bundle
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.contracts import (
    ConsoleJob,
    DeploymentReviewProjection,
    EvidenceProjection,
    IdempotencyRecord,
    JobState,
    ReleaseCandidate,
    WorkerDocument,
    utc_now,
)
from aigp_console_api.main import create_app
from aigp_console_api.providers.aws.reference import adoption_factory
from aigp_console_api.state import ConsoleState


@pytest.fixture
def enterprise_wire(monkeypatch):
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    state = ConsoleState()
    apply_adoption_bundle(state, adoption_factory())
    system = state.systems["system:reference"]
    candidate = ReleaseCandidate(
        candidate_ref="candidate:enterprise",
        release_id="release:enterprise",
        system_ref=system.system_ref,
        system_digest=system.digest,
        control_profile_ref=system.control_profile_ref,
        control_profile_digest=system.control_profile_digest,
        source_revision="commit:enterprise",
        signature_ref="issuer:enterprise-signed",
        ci_profile_ref="ci:reference@1",
        state="certified",
        evidence_refs=(),
        created_at=utc_now(),
    )
    state.candidates[candidate.candidate_ref] = candidate
    state.deployment_reviews["review:enterprise"] = DeploymentReviewProjection(
        review_ref="review:enterprise",
        candidate_ref=candidate.candidate_ref,
        target_ref="target:reference",
        environment=system.environment,
        application_ref=system.application_ref,
        requested_by_ref="actor:enterprise",
        job_ref="job:enterprise-review",
        journey_ref="journey:enterprise-review",
        state="ready",
        created_at=utc_now(),
        updated_at=utc_now(),
        plan_digest="a" * 64,
    )
    identity = PrincipalIdentity(
        principal_type=PrincipalType.HUMAN,
        subject_key="actor:enterprise",
        identity_provider="local",
        security_domain_id="security-domain:reference",
    )
    holder = [ConsolePrincipal(identity, frozenset({"*"}), frozenset({"*"}))]
    app = create_app(state)
    app.dependency_overrides[resolve_principal] = lambda: holder[0]
    return TestClient(app, raise_server_exceptions=False), state, holder


@pytest.mark.parametrize(
    "field,value",
    [
        ("policy_profile_refs", []),
        ("identity_profile_ref", "identity:untrusted@1"),
        ("ci_profile_ref", None),
        ("deployment_profile_ref", None),
        ("mode", "log_only"),
    ],
)
def test_editing_control_json_cannot_weaken_universal_baseline(
    enterprise_wire, field, value
):
    client, state, _ = enterprise_wire
    profile = next(iter(state.profiles.values())).model_dump(mode="json")
    profile.update(profile_id="control:weakened", version=2)
    profile[field] = value
    before = dict(state.drafts)
    response = client.post("/v1/control/drafts", json=profile)
    assert response.status_code == 422
    assert state.drafts == before


def test_raw_build_manifest_cannot_select_a_weaker_profile(enterprise_wire):
    client, state, _ = enterprise_wire
    current = next(iter(state.profiles.values()))
    weakened = current.model_copy(
        update={"profile_id": "control:weakened", "policy_profile_refs": ()}
    )
    ref = "control:weakened@1"
    state.profiles[ref] = weakened
    system = state.systems["system:reference"]
    edited = system.model_dump(mode="json")
    edited.update(control_profile_ref=ref, control_profile_digest=weakened.digest)
    response = client.post("/v1/build/systems", json=edited)
    assert response.status_code == 422
    assert state.systems[system.system_ref] == system
    assert not state.jobs


@pytest.mark.parametrize(
    "role,actions",
    [
        ("builder", {"build:read", "build:edit", "build:ci", "build:nominate"}),
        ("admin", {"control:read", "control:draft", "control:activate", "governance:manage", "enterprise:admin", "fleet:read"}),
        ("observer", {"fleet:read", "releases:read", "evidence:query"}),
    ],
)
@pytest.mark.parametrize(
    "path,payload",
    [
        (
            "/v1/execute/deployment-reviews",
            {
                "candidate_ref": "candidate:enterprise",
                "target_ref": "target:reference",
            },
        ),
        (
            "/v1/execute/deployment-reviews/review:enterprise/approval",
            {"expected_plan_digest": "a" * 64},
        ),
        (
            "/v1/execute/deployment-reviews/review:enterprise/execute",
            {"expected_plan_digest": "a" * 64},
        ),
    ],
)
@pytest.mark.parametrize("reference_state", ["existing", "unknown"])
def test_non_operator_direct_execution_requests_are_denied(
    enterprise_wire, role, actions, path, payload, reference_state
):
    client, state, holder = enterprise_wire
    holder[0] = replace(
        holder[0],
        actions=frozenset(actions),
        scope_refs=frozenset({"application:reference", "environment:reference"}),
    )
    before = dict(state.deployment_reviews)
    if reference_state == "unknown":
        class ForbiddenLookup(dict):
            def get(self, *args, **kwargs):
                pytest.fail("Unauthorized deployment requests must be denied before looking up resources")
        if path == "/v1/execute/deployment-reviews":
            payload = {**payload, "target_ref": "target:unregistered"}
            state.targets = ForbiddenLookup(state.targets)
        else:
            path = path.replace("review:enterprise", "review:unregistered")
            state.deployment_reviews = ForbiddenLookup(state.deployment_reviews)
    response = client.post(
        path, json=payload, headers={"Idempotency-Key": role + "-bypass"}
    )
    assert response.status_code == 403
    assert state.deployment_reviews == before
    assert not state.approvals
    assert not state.jobs


@pytest.mark.parametrize("path,payload,action", [
    ("/v1/execute/deployment-reviews",
     {"candidate_ref": "candidate:enterprise", "target_ref": "target:unregistered"}, "execute:prepare"),
    ("/v1/execute/deployment-reviews/review:unregistered/approval",
     {"expected_plan_digest": "a" * 64}, "execute:approve"),
    ("/v1/execute/deployment-reviews/review:unregistered/execute",
     {"expected_plan_digest": "a" * 64}, "execute:promote"),
])
def test_authorized_operator_unknown_resource_is_not_found(enterprise_wire, path, payload, action):
    client, state, holder = enterprise_wire
    holder[0] = replace(
        holder[0], actions=frozenset({action}),
        scope_refs=frozenset({"application:reference", "environment:reference"}),
    )
    response = client.post(path, json=payload, headers={"Idempotency-Key": "operator-unknown"})
    assert response.status_code == 404
    assert not state.approvals
    assert not state.jobs


def _old_unused_candidate(state):
    original = state.candidates["candidate:enterprise"]
    old = original.model_copy(
        update={
            "candidate_ref": "candidate:old-unused",
            "created_at": utc_now() - timedelta(days=1),
        }
    )
    state.candidates[old.candidate_ref] = old
    for index in range(2):
        candidate = original.model_copy(
            update={
                "candidate_ref": f"candidate:recent-{index}",
                "created_at": utc_now() + timedelta(seconds=index),
            }
        )
        state.candidates[candidate.candidate_ref] = candidate
    return old


@pytest.mark.parametrize(
    "reference_kind",
    ["expired-review", "promotion", "nomination", "worker", "evidence", "idempotency"],
)
def test_old_candidate_is_protected_by_every_other_reference(
    enterprise_wire, reference_kind
):
    from aigp_console_api.enterprise import retention_preview

    _, state, _ = enterprise_wire
    old = _old_unused_candidate(state)
    if reference_kind == "expired-review":
        review = state.deployment_reviews["review:enterprise"].model_copy(
            update={
                "review_ref": "review:expired-history",
                "candidate_ref": old.candidate_ref,
                "expires_at": utc_now() - timedelta(hours=1),
                "state": "failed",
            }
        )
        state.deployment_reviews[review.review_ref] = review
    elif reference_kind in {"promotion", "nomination"}:
        getattr(state, reference_kind + "s")["history:other"] = {
            "candidate_ref": old.candidate_ref
        }
    elif reference_kind == "worker":
        state.worker_documents["command:unrelated"] = WorkerDocument(
            document_ref="command:unrelated",
            attributes={"nested": [{"candidate_ref": old.candidate_ref}]},
        )
    elif reference_kind == "evidence":
        state.evidence["evidence:other"] = EvidenceProjection(
            evidence_ref="evidence:other",
            journey_ref="journey:other",
            category="Audit history",
            outcome="passed",
            producer="adopter:other",
            observed_at=utc_now(),
            attributes={"nested": [old.candidate_ref]},
        )
    else:
        state.idempotency["other-command"] = IdempotencyRecord(
            idempotency_key="other-command",
            operation="adopter.pending-operation",
            request_digest="sha256:" + "a" * 64,
            result_ref="result:other",
            secondary_ref=old.candidate_ref,
            created_at=utc_now(),
        )
    preview = retention_preview(state, {"application:reference"})
    selected = next(item for item in preview.items if item.ref == old.candidate_ref)
    assert selected.disposition == "protected"
    assert selected.reasons


def test_retention_rejects_a_new_reference_after_preview(enterprise_wire):
    from aigp_console_api.enterprise import apply_retention, retention_preview

    _, state, _ = enterprise_wire
    old = _old_unused_candidate(state)
    before = retention_preview(state, {"application:reference"})
    assert next(item for item in before.items if item.ref == old.candidate_ref).disposition == "archive"
    state.nominations["nomination:new"] = {"candidate_ref": old.candidate_ref}
    with pytest.raises(HTTPException) as raised:
        apply_retention(
            state, before.preview_digest, "actor:administrator", {"application:reference"}
        )
    assert raised.value.status_code == 409
    assert old.candidate_ref not in state.archives
    assert old.candidate_ref in state.candidates


def test_archive_preserves_candidate_and_idempotent_ci_proof(enterprise_wire):
    from aigp_console_api.enterprise import apply_retention, retention_preview

    _, state, _ = enterprise_wire
    old = _old_unused_candidate(state)
    proof = IdempotencyRecord(
        idempotency_key="ci:original",
        operation="build.submit_ci",
        request_digest="sha256:" + "b" * 64,
        result_ref="job:original-ci",
        secondary_ref=old.candidate_ref,
        created_at=utc_now() - timedelta(days=1),
    )
    state.idempotency[proof.idempotency_key] = proof
    state.jobs[proof.result_ref] = ConsoleJob(
        job_ref=proof.result_ref,
        kind="ci",
        state=JobState.SUCCEEDED,
        requested_by_ref="actor:enterprise",
        scope_ref="application:reference",
        journey_ref="journey:original-ci",
        created_at=utc_now() - timedelta(days=1),
        updated_at=utc_now() - timedelta(days=1),
    )
    preview = retention_preview(state, {"application:reference"})
    apply_retention(
        state, preview.preview_digest, "actor:administrator", {"application:reference"}
    )
    assert old.candidate_ref in state.archives
    assert state.candidates[old.candidate_ref] == old
    assert state.idempotency[proof.idempotency_key] == proof


def test_failed_reference_evidence_does_not_claim_a_verified_runtime(
    enterprise_wire,
):
    from aigp_console_api.enterprise import fleet

    _, state, _ = enterprise_wire
    review = state.deployment_reviews["review:enterprise"].model_copy(
        update={"state": "verified", "evidence_refs": ("evidence:failed-path",)}
    )
    state.deployment_reviews[review.review_ref] = review
    state.evidence["evidence:failed-path"] = EvidenceProjection(
        evidence_ref="evidence:failed-path",
        journey_ref=review.journey_ref,
        category="Post-deployment data path",
        outcome="failed",
        producer="reference-adoption-worker",
        observed_at=utc_now(),
        attributes={"reason": "Runtime probe failed"},
    )
    deployment = fleet(state)[0]
    assert deployment.runtime_status == "unknown"
    assert deployment.telemetry_status == "unknown"


def approve_release(state, candidate_ref):
    from aigp_console_api.qualification import ReleaseRecord, release_key

    digest = "sha256:" + "a" * 64
    state.release_records[release_key(candidate_ref)] = ReleaseRecord(
        release_ref=release_key(candidate_ref), candidate_ref=candidate_ref, application_ref="application:reference",
        control_scope_ref="application:reference", bundle_version=1, bundle_digest=digest, kit_digest=digest,
        conformance_report_digest=digest, signature_ref="issuer:enterprise-signed", stage="approved",
        evidence="approved", submitted_by_ref="actor:builder", updated_at=utc_now())


def test_builder_nomination_is_idempotent_and_does_not_start_deployment(
    enterprise_wire,
):
    client, state, holder = enterprise_wire
    holder[0] = replace(
        holder[0],
        actions=frozenset({"build:read", "build:edit", "build:ci", "build:nominate"}),
        scope_refs=frozenset({"application:reference", "environment:reference"}),
    )
    before = dict(state.deployment_reviews)
    approve_release(state, "candidate:enterprise")
    payload = {
        "candidate_ref": "candidate:enterprise",
        "target_ref": "target:reference",
    }
    headers = {"Idempotency-Key": "nominate:enterprise"}
    first = client.post("/v1/build/nominations", json=payload, headers=headers)
    assert first.status_code in {200, 201}
    second = client.post("/v1/build/nominations", json=payload, headers=headers)
    assert second.status_code == first.status_code
    assert second.json() == first.json()
    assert len(state.nominations) == 1
    assert state.deployment_reviews == before
    assert not state.jobs
    assert not state.approvals


def test_nomination_cannot_combine_action_and_another_roles_scope(
    enterprise_wire,
):
    client, state, holder = enterprise_wire
    holder[0] = replace(
        holder[0],
        actions=frozenset({"build:read", "build:nominate"}),
        scope_refs=frozenset(
            {"application:reference", "environment:reference", "application:sandbox"}
        ),
        action_scope_refs={
            "build:read": frozenset({"application:reference", "environment:reference"}),
            "build:nominate": frozenset({"application:sandbox"}),
        },
    )
    result = client.post(
        "/v1/build/nominations",
        json={
            "candidate_ref": "candidate:enterprise",
            "target_ref": "target:reference",
        },
        headers={"Idempotency-Key": "nominate:mixed-scope"},
    )
    assert result.status_code == 403
    assert not state.nominations
    assert "nominate:mixed-scope" not in state.idempotency


def test_immutable_candidate_ownership_survives_current_system_edit(
    enterprise_wire,
):
    from aigp_console_api.enterprise import retention_preview

    _, state, _ = enterprise_wire
    old = _old_unused_candidate(state)
    original_system = state.systems[old.system_ref]
    state.candidate_systems[old.candidate_ref] = original_system
    state.systems[old.system_ref] = original_system.model_copy(
        update={"application_ref": "application:other", "version": 10}
    )
    preview = retention_preview(state, {"application:reference"})
    assert any(item.ref == old.candidate_ref for item in preview.items)
