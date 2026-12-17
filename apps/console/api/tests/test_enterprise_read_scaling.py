"""Remote history reads are bounded by collections and transaction batches."""
from datetime import timedelta

import pytest

from aigp_console_api.adoption import apply_adoption_bundle
from aigp_console_api.contracts import ReleaseCandidate, utc_now
from aigp_console_api.enterprise import _RETENTION_COLLECTIONS, apply_retention, retention_preview
from aigp_console_api.providers.aws.reference import adoption_factory
from aigp_console_api.state import ConsoleState


class RemoteLikeMap(dict):
    def __init__(self, values):
        super().__init__(values)
        self.bulk_reads = 0
        self.point_reads = 0

    def items(self):
        self.bulk_reads += 1
        return list(super().items())

    def get(self, key, default=None):
        self.point_reads += 1
        return super().get(key, default)

    def values(self):
        raise AssertionError("Planner should materialize a collection once through bulk items")

    def __iter__(self):
        raise AssertionError("Planner should not iterate keys and retrieve each remote document")


def history(size):
    state = ConsoleState()
    apply_adoption_bundle(state, adoption_factory())
    manifest = state.systems["system:reference"]
    for index in range(size):
        candidate = ReleaseCandidate(
            candidate_ref=f"candidate:history-{index}", release_id=f"release:history-{index}",
            system_ref=manifest.system_ref, system_digest=manifest.digest,
            control_profile_ref=manifest.control_profile_ref, control_profile_digest=manifest.control_profile_digest,
            source_revision=f"commit:history-{index}", signature_ref="signature:fixture",
            ci_profile_ref="ci:reference@1", state="certified", evidence_refs=(),
            created_at=utc_now() - timedelta(minutes=size - index),
        )
        state.candidates[candidate.candidate_ref] = candidate
        state.candidate_systems[candidate.candidate_ref] = manifest
    for name in (*_RETENTION_COLLECTIONS, "candidate_availability"):
        setattr(state, name, RemoteLikeMap(getattr(state, name)))
    return state


def test_retention_materializes_each_collection_once_without_point_reads():
    state = history(80)
    preview = retention_preview(state, {"application:reference"})
    assert sum(row.disposition == "keep" for row in preview.items) == 2
    assert sum(row.disposition == "archive" for row in preview.items) == 78
    for name in _RETENTION_COLLECTIONS:
        assert getattr(state, name).bulk_reads == 1
        assert getattr(state, name).point_reads == 0


def test_archive_rechecks_once_per_batch_and_retains_every_cas_fence():
    state = history(83)
    preview = retention_preview(state, {"application:reference"})
    batches = []

    def transaction(records):
        batches.append(records)
        for name, key, value, _expected in records:
            getattr(state, name)[key] = value

    state.persist_transaction = transaction
    result = apply_retention(state, preview.preview_digest, "actor:admin", {"application:reference"})
    assert len(result.archived_refs) == 81
    assert len(batches) == 3
    assert [len(records) for records in batches] == [80, 80, 2]
    for records in batches:
        archived = {key for name, key, _value, _expected in records if name == "archives"}
        guarded = {key for name, key, _value, _expected in records if name == "candidate_availability"}
        assert archived == guarded
    # initial explicit preview, apply preview, three fresh batch checks, final preview
    assert state.candidates.bulk_reads == 6
    assert state.candidate_availability.bulk_reads == 3
    assert all(getattr(state, name).point_reads == 0 for name in _RETENTION_COLLECTIONS)


def test_job_inventory_bulk_reads_and_keeps_action_scope_pairs(monkeypatch):
    from fastapi.testclient import TestClient

    from agentic_harness.shared.identity import PrincipalIdentity, PrincipalType
    from aigp_console_api.auth import ConsolePrincipal, resolve_principal
    from aigp_console_api.contracts import ConsoleJob, JobState
    from aigp_console_api.main import create_app

    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    state = ConsoleState()
    apply_adoption_bundle(state, adoption_factory())
    for index in range(80):
        job = ConsoleJob(
            job_ref=f"job:inventory-{index}", kind="ci", state=JobState.SUCCEEDED,
            requested_by_ref="actor:builder", scope_ref="application:reference",
            journey_ref=f"journey:inventory-{index}", created_at=utc_now(), updated_at=utc_now(),
        )
        state.jobs[job.job_ref] = job
    app = create_app(state)
    collections = ("jobs", "scopes", "deployment_reviews", "systems", "idempotency", "nominations")
    for name in collections:
        setattr(state, name, RemoteLikeMap(getattr(state, name)))
    principal = ConsolePrincipal(
        identity=PrincipalIdentity(
            principal_type=PrincipalType.HUMAN, subject_key="actor:builder",
            identity_provider="local", security_domain_id="security-domain:local",
        ),
        actions=frozenset({"build:read", "fleet:read"}),
        scope_refs=frozenset({"application:reference", "environment:reference"}),
        action_scope_refs={"build:read": frozenset({"application:reference"}),
                           "fleet:read": frozenset({"environment:reference"})},
    )
    app.dependency_overrides[resolve_principal] = lambda: principal
    client = TestClient(app)
    assert len(client.get("/v1/jobs").json()) == 80
    for name in collections:
        assert getattr(state, name).bulk_reads == 1
        assert getattr(state, name).point_reads == 0
    # The next request has a new grant set. Cached decisions must not survive it.
    from dataclasses import replace
    principal = replace(principal, action_scope_refs={
        "build:read": frozenset({"environment:reference"}),
        "fleet:read": frozenset({"application:reference"}),
    })
    assert client.get("/v1/jobs").json() == []


@pytest.mark.parametrize("collection", ["runtime_observations", "configured_runtime_observations"])
def test_runtime_inventory_usage_protects_a_candidate_even_without_review(collection):
    from aigp_console_api.enterprise_contracts import RuntimeObservation

    state = history(3)
    stamp = utc_now()
    observation = RuntimeObservation(
        observation_ref="observation:retention", candidate_ref="candidate:history-0",
        target_ref="target:reference", application_ref="application:reference",
        environment="environment:reference", runtime_status="running",
        observed_at=stamp - timedelta(minutes=2), expires_at=stamp - timedelta(minutes=1),
        owner_ref="owner:registered-adopter", source="inventory:registered-adopter",
    )
    getattr(state, collection)[observation.observation_ref] = observation
    preview = retention_preview(state, {"application:reference"})
    oldest = next(item for item in preview.items if item.ref == observation.candidate_ref)
    assert oldest.disposition == "protected"
    assert "referenced-by-" + collection.replace("_", "-") in oldest.reasons


def test_build_asset_reference_to_an_older_candidate_protects_it():
    state = history(3)
    manifest = state.systems["system:reference"]
    agent = manifest.agents[0].model_copy(update={"prompt_bundle_ref": "candidate:history-0"})
    state.systems[manifest.system_ref] = manifest.model_copy(update={"agents": (agent,)})
    preview = retention_preview(state, {"application:reference"})
    oldest = next(item for item in preview.items if item.ref == "candidate:history-0")
    assert oldest.disposition == "protected"
    assert "referenced-by-systems" in oldest.reasons
