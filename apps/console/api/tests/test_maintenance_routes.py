"""Actual maintenance HTTP/CAS gates using real local signatures and finite clients."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from apps.console.api.tests.test_native_maintenance_owner import NativeMaintenanceFixture
from apps.console.api.tests.test_onboarding_coordination import (
    SCOPE,
    assert_original_unchanged,
    envelope,
    principal,
)
from aigp_console_api.auth import resolve_principal
from aigp_console_api.onboarding import maintenance_routes as routes
from aigp_console_api.onboarding.coordination import TARGET_SCOPE, target_fence_ref
from aigp_console_api.onboarding.coordination_maintenance import (
    HOLD_KIND,
    RELEASE_KIND,
    STATUS_KIND,
    MaintenanceHold,
    MaintenanceHoldStatus,
    MaintenanceRelease,
)
from aigp_console_api.onboarding.maintenance_review_contracts import MaintenanceReview
from aigp_console_api.onboarding.service import INDEX_SCOPE, actor, binding_key, header
from aigp_console_api.onboarding_contracts import (
    CommandResult,
    ScopeBindingIndex,
    TargetFence,
    changed,
)
from aigp_console_api.onboarding_repository import Write
from aigp_console_api.providers.aws.coordination_maintenance_owner import NativeMaintenanceOwnerPort


def expiring(user, *, expired=False):
    return replace(user, identity=user.identity.model_copy(update={
        "expires_at": datetime.now(UTC) + timedelta(minutes=-1 if expired else 5)}))


class HttpFixture:
    def __init__(self, monkeypatch):
        self.native = NativeMaintenanceFixture()
        f, s = self.native, self.native.scenario
        index_ref = binding_key(s.binding.application_ref, s.binding.environment)
        s.repository.insert(INDEX_SCOPE, "binding-index", index_ref, ScopeBindingIndex(
            **header(index_ref, INDEX_SCOPE, actor(s.user)),
            application_ref=s.binding.application_ref, environment=s.binding.environment,
            environment_binding_ref=s.binding.ref, binding_scope_ref=s.binding.scope_ref))
        self.owner = expiring(s.user)
        self.request_user = self.owner
        self.current_user = self.owner
        s.service.authority = SimpleNamespace(principal_resolver=lambda _: self.current_user)
        s.service.application_adapter_composition = f.composition
        self.constructed = []

        def installed_port(composition, policy, *, authority_check, **packets):
            assert composition is f.composition and policy == f.policy
            port = NativeMaintenanceOwnerPort(
                composition, policy, authority_check=authority_check,
                clients=f.port.reader.clients, **packets)
            self.constructed.append(port)
            return port

        # Only provider clients are controlled. Signature verification, actual
        # native port, authentication checks, route service and transactions run.
        monkeypatch.setattr(routes, "NativeMaintenanceOwnerPort", installed_port)
        self.app = FastAPI()
        routes.register_maintenance_routes(self.app, s.service)
        self.app.dependency_overrides[resolve_principal] = lambda: self.request_user
        self.client = TestClient(self.app)
        self.prefix = (
            "/v1/onboarding/applications/" + quote(s.binding.application_ref, safe="")
            + "/environments/" + quote(s.binding.environment, safe="")
            + "/coordination/maintenance"
        )
        self.review_command = envelope(routes.NativeMaintenanceReviewPayload, {
            "legacy_operation_ref": f.legacy.operation_ref,
            "legacy_effect_ref": f.legacy.effect_ref,
            "legacy_target_identity": f.policy.infrastructure_binding.shared_resource_ref,
            "manifest": f.maintenance_manifest, "policy_ref": f.policy.policy_ref,
            "classification_artifact": f.port.classification_artifact,
        })

    def post(self, suffix, command, key):
        return self.client.post(self.prefix + suffix,
            json=command.model_dump(mode="json"), headers={"Idempotency-Key": key})

    def review(self):
        response = self.post("/reviews", self.review_command, "http-review")
        assert response.status_code == 201, response.text
        self.native.review = MaintenanceReview.model_validate(response.json())
        return response

    def acquire_command(self):
        return envelope(routes.MaintenanceAcquirePayload, {
            "policy_ref": self.native.policy.policy_ref, "review_ref": self.native.review.ref},
            subject=self.native.review.ref, revision=self.native.review.revision)

    def acquire(self):
        self.review()
        response = self.post("/holds", self.acquire_command(), "http-acquire")
        assert response.status_code == 201, response.text
        self.native.hold = MaintenanceHold.model_validate(response.json())
        return response

    def release_command(self):
        return envelope(routes.MaintenanceReleasePayload, {
            "policy_ref": self.native.policy.policy_ref, "hold_ref": self.native.hold.ref,
            "release_artifact": self.native.port.release_artifact},
            subject=self.native.hold.ref, revision=self.native.hold.revision)

    def prepare_release(self):
        self.native.prepare_release()
        return self.release_command()


def test_actual_route_inventory_denies_unauthenticated_before_any_provider_or_write(monkeypatch):
    h = HttpFixture(monkeypatch)

    def unauthenticated():
        raise HTTPException(401, "Controlled missing owned identity")

    h.app.dependency_overrides[resolve_principal] = unauthenticated
    before = dict(h.native.scenario.repository.records)
    touched = set()
    for path, methods in h.app.openapi()["paths"].items():
        for method in methods:
            if method not in {"get", "post"}:
                continue
            actual = path.replace("{application_ref}", quote(h.native.scenario.binding.application_ref, safe=""))
            actual = actual.replace("{environment}", quote(h.native.scenario.binding.environment, safe=""))
            actual = actual.replace("{review_ref}", "review:private")
            response = h.client.request(method, actual,
                json={} if method == "post" else None, headers={"Idempotency-Key": "denied"})
            assert response.status_code == 401, (method, path, response.text)
            touched.add((method, path))
    assert len(touched) == 5
    assert not h.constructed and not h.native.native.calls
    assert h.native.scenario.repository.records == before


def test_real_signed_http_review_hold_release_and_exact_command_replay_are_persisted(monkeypatch):
    h = HttpFixture(monkeypatch)
    reviewed = h.review()
    get = h.client.get(h.prefix + "/reviews/" + quote(h.native.review.ref, safe=""))
    assert get.status_code == 200 and get.json() == reviewed.json()
    assert h.post("/reviews", h.review_command, "http-review").json() == reviewed.json()
    acquire = h.acquire_command()
    held = h.post("/holds", acquire, "http-acquire")
    assert held.status_code == 201, held.text
    h.native.hold = MaintenanceHold.model_validate(held.json())
    assert h.post("/holds", acquire, "http-acquire").json() == held.json()
    release = h.prepare_release()
    released = h.post("/releases", release, "http-release")
    assert released.status_code == 201, released.text
    assert h.post("/releases", release, "http-release").json() == released.json()
    result = MaintenanceRelease.model_validate(released.json())
    repo = h.native.scenario.repository
    assert repo.get(SCOPE, RELEASE_KIND, result.ref, MaintenanceRelease) == result
    status = repo.get(SCOPE, STATUS_KIND,
        h.native.maintenance._status_ref(h.native.hold.ref), MaintenanceHoldStatus)
    assert status.state == "released" and status.release_ref == result.ref
    fence = repo.get(TARGET_SCOPE, "target", h.native.hold.infrastructure_fence_ref, TargetFence)
    assert fence.unresolved is False and fence.operation_ref is None
    commands = repo.list(SCOPE, "command", CommandResult)
    assert len(commands) == 3
    assert {command.result_kind for command in commands} == {
        "coordination-maintenance-review", HOLD_KIND, RELEASE_KIND}
    assert h.native.kms.calls and h.native.native.calls
    assert_original_unchanged(h.native.scenario)


@pytest.mark.parametrize("suffix", ["/reviews", "/holds", "/releases"])
@pytest.mark.parametrize("role", ["builder", "observer", "wildcard", "expired"])
def test_each_mutation_requires_current_finite_owner_identity(suffix, role, monkeypatch):
    h = HttpFixture(monkeypatch)
    if suffix == "/holds":
        h.review()
        command = h.acquire_command()
    elif suffix == "/releases":
        h.acquire()
        command = h.prepare_release()
    else:
        command = h.review_command
    users = {
        "builder": expiring(principal(("onboarding:read", "onboarding:plan", "onboarding:apply"))),
        "observer": expiring(principal(("onboarding:read",))),
        "wildcard": expiring(principal(("*",))),
        "expired": expiring(h.owner, expired=True),
    }
    h.request_user = h.current_user = users[role]
    before = dict(h.native.scenario.repository.records)
    response = h.post(suffix, command, "forbidden-" + role)
    assert response.status_code == 403, response.text
    assert h.native.scenario.repository.records == before
    assert_original_unchanged(h.native.scenario)


@pytest.mark.parametrize("change", ["revoked-action", "changed-subject", "wrong-domain", "missing-resolver"])
def test_live_idp_authority_change_denies_owner_command_before_signed_packet_reads(change, monkeypatch):
    h = HttpFixture(monkeypatch)
    if change == "revoked-action":
        h.current_user = expiring(principal(("onboarding:read",)))
    elif change == "changed-subject":
        h.current_user = replace(h.owner, identity=h.owner.identity.model_copy(
            update={"subject_key": "controlled-other-subject"}))
    elif change == "wrong-domain":
        h.current_user = replace(h.owner, identity=h.owner.identity.model_copy(
            update={"security_domain_id": "security-domain:foreign"}))
    else:
        h.native.scenario.service.authority = SimpleNamespace()
    before = dict(h.native.scenario.repository.records)
    response = h.post("/reviews", h.review_command, "changed-current")
    assert response.status_code == (503 if change == "missing-resolver" else 403), response.text
    assert h.native.scenario.repository.records == before and not h.constructed
    assert not h.native.native.calls


def test_read_only_review_visibility_is_exactly_scoped_and_does_not_grant_hold(monkeypatch):
    h = HttpFixture(monkeypatch)
    h.review()
    h.request_user = expiring(principal(("onboarding:read",)))
    read = h.client.get(h.prefix + "/reviews/" + quote(h.native.review.ref, safe=""))
    assert read.status_code == 200
    denied = h.post("/holds", h.acquire_command(), "observer-cannot-acquire")
    assert denied.status_code == 403
    h.request_user = expiring(principal(("onboarding:read",), scope="application-environment:foreign"))
    denied_read = h.client.get(h.prefix + "/reviews/" + quote(h.native.review.ref, safe=""))
    assert denied_read.status_code == 403
    assert_original_unchanged(h.native.scenario)


@pytest.mark.parametrize("phase", ["holds", "releases"])
def test_stale_subject_revision_cannot_write_hold_release_or_idempotency_record(phase, monkeypatch):
    h = HttpFixture(monkeypatch)
    if phase == "holds":
        h.review()
        command = h.acquire_command()
    else:
        h.acquire()
        command = h.prepare_release()
    command = command.model_copy(update={"expected_revision": 99})
    before = dict(h.native.scenario.repository.records)
    response = h.post("/" + phase, command, "stale-revision")
    assert response.status_code == 409, response.text
    assert h.native.scenario.repository.records == before


@pytest.mark.parametrize("suffix", ["/reviews", "/holds", "/releases"])
def test_changed_command_under_existing_key_conflicts_without_repeating_work(suffix, monkeypatch):
    h = HttpFixture(monkeypatch)
    if suffix == "/reviews":
        command, key = h.review_command, "http-review"
        h.review()
    elif suffix == "/holds":
        h.acquire()
        command, key = h.acquire_command(), "http-acquire"
    else:
        h.acquire()
        command, key = h.prepare_release(), "http-release"
        first = h.post(suffix, command, key)
        assert first.status_code == 201, first.text
    changed_command = (
        command.model_copy(update={"payload": command.payload.model_copy(update={
            "classification_artifact": h.native.scenario.new_payload})})
        if suffix == "/reviews" else
        command.model_copy(update={"expected_revision": command.expected_revision + 1})
    )
    before = dict(h.native.scenario.repository.records)
    response = h.post(suffix, changed_command, key)
    assert response.status_code == 409, response.text
    assert h.native.scenario.repository.records == before


def test_hold_and_command_commit_share_one_atomic_transaction_under_old_snapshot_race(monkeypatch):
    h = HttpFixture(monkeypatch)
    h.review()
    s, original, fired = h.native.scenario, h.native.scenario.repository.transaction, False

    def transaction(actions):
        nonlocal fired
        if not fired and any(action.kind == HOLD_KIND for action in actions):
            fired = True
            original((Write(SCOPE, "snapshot", s.old_snapshot.ref,
                changed(s.old_snapshot, "actor:controlled", source_revision="b" * 40), 1),))
        return original(actions)

    s.repository.transaction = transaction
    response = h.post("/holds", h.acquire_command(), "racing-hold")
    assert response.status_code == 409, response.text
    assert fired and not s.repository.list(SCOPE, HOLD_KIND, MaintenanceHold)
    assert not any(command.action.endswith("maintenance-acquire")
                   for command in s.repository.list(SCOPE, "command", CommandResult))
    assert s.repository.get(TARGET_SCOPE, "target",
        target_fence_ref(h.native.policy.infrastructure_binding.identity), TargetFence) is None
    assert s.repository.get(TARGET_SCOPE, "target", s.old_fence.ref, TargetFence) == s.old_fence


def test_release_and_command_cas_rollback_leave_existing_hold_and_unknown_unchanged(monkeypatch):
    h = HttpFixture(monkeypatch)
    h.acquire()
    release = h.prepare_release()
    s, original, fired = h.native.scenario, h.native.scenario.repository.transaction, False
    status_ref = h.native.maintenance._status_ref(h.native.hold.ref)

    def transaction(actions):
        nonlocal fired
        if not fired and any(action.kind == RELEASE_KIND for action in actions):
            fired = True
            status = s.repository.get(SCOPE, STATUS_KIND, status_ref, MaintenanceHoldStatus)
            original((Write(SCOPE, STATUS_KIND, status_ref,
                changed(status, "actor:controlled"), status.revision),))
        return original(actions)

    s.repository.transaction = transaction
    response = h.post("/releases", release, "racing-release")
    assert response.status_code == 409, response.text
    assert fired and not s.repository.list(SCOPE, RELEASE_KIND, MaintenanceRelease)
    assert not any(command.action.endswith("maintenance-release")
                   for command in s.repository.list(SCOPE, "command", CommandResult))
    fence = s.repository.get(TARGET_SCOPE, "target", h.native.hold.infrastructure_fence_ref, TargetFence)
    assert fence.unresolved and fence.operation_ref == h.native.hold.ref
    assert_original_unchanged(s)


def test_arbitrary_artifact_or_policy_selectors_cannot_choose_trust_or_resource_scope(monkeypatch):
    h = HttpFixture(monkeypatch)
    payload = h.review_command.payload.model_copy(update={"policy_ref": "maintenance-policy:unapproved"})
    response = h.post("/reviews", h.review_command.model_copy(update={"payload": payload}), "bad-policy")
    assert response.status_code == 409 and not h.constructed
    payload = h.review_command.payload.model_copy(update={"classification_artifact": h.native.scenario.new_payload})
    response = h.post("/reviews", h.review_command.model_copy(update={"payload": payload}), "not-signed")
    assert response.status_code == 503, response.text
    assert not h.native.native.calls
    assert_original_unchanged(h.native.scenario)


def test_current_owned_identity_expiring_during_native_reads_cannot_publish_review(monkeypatch):
    h = HttpFixture(monkeypatch)
    before = dict(h.native.scenario.repository.records)
    h.native.native.after_read = lambda _: setattr(
        h, "current_user", expiring(h.owner, expired=True))
    response = h.post("/reviews", h.review_command, "identity-expired-during-read")
    assert response.status_code == 503, response.text
    assert h.native.native.calls
    assert h.native.scenario.repository.records == before
    assert_original_unchanged(h.native.scenario)
