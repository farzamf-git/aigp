"""Inventory joins must not turn stale or foreign observations into live agents."""
from datetime import timedelta

import pytest

from aigp_console_api.adoption import apply_adoption_bundle
from aigp_console_api.contracts import (
    ConsoleJob,
    DeploymentReviewProjection,
    HealthProjection,
    JobState,
    ReleaseCandidate,
    utc_now,
)
from aigp_console_api.enterprise import fleet
from aigp_console_api.enterprise_contracts import RuntimeObservation
from aigp_console_api.providers.aws.reference import adoption_factory
from aigp_console_api.state import ConsoleState


@pytest.fixture
def deployment():
    state = ConsoleState()
    apply_adoption_bundle(state, adoption_factory())
    system = state.systems["system:reference"]
    stamp = utc_now()
    candidate = ReleaseCandidate(
        candidate_ref="candidate:inventory", release_id="release:inventory",
        system_ref=system.system_ref, system_digest=system.digest,
        control_profile_ref=system.control_profile_ref, control_profile_digest=system.control_profile_digest,
        source_revision="commit:inventory", signature_ref="signature:inventory",
        ci_profile_ref="ci:reference@1", state="certified", created_at=stamp, evidence_refs=(),
    )
    state.candidates[candidate.candidate_ref] = candidate
    state.candidate_systems[candidate.candidate_ref] = system
    state.deployment_reviews["review:inventory"] = DeploymentReviewProjection(
        review_ref="review:inventory", candidate_ref=candidate.candidate_ref, target_ref="target:reference",
        environment=system.environment, application_ref=system.application_ref,
        requested_by_ref="actor:deployer", job_ref="job:inventory", journey_ref="journey:inventory",
        state="verified", created_at=stamp - timedelta(seconds=15), updated_at=stamp - timedelta(seconds=10),
    )
    observation = RuntimeObservation(
        observation_ref="observation:inventory", candidate_ref=candidate.candidate_ref,
        target_ref="target:reference", application_ref=system.application_ref, environment=system.environment,
        agent_refs=("agent:digest",), runtime_status="running",
        observed_at=stamp - timedelta(seconds=5), expires_at=stamp + timedelta(minutes=5),
        owner_ref="owner:registered-adopter", source="telemetry:registered-inventory",
        location_ref="runtime:registered-agent-instance", evidence_refs=("evidence:heartbeat",),
    )
    return state, observation


def test_configured_inventory_is_read_projection_and_joins_exact_deployment(deployment):
    state, observation = deployment
    apply_adoption_bundle(state, {"runtime_observations": [observation.model_dump(mode="json")]})
    assert state.runtime_observations == {}
    projected = fleet(state)[0]
    assert projected.runtime_status == "running"
    assert projected.telemetry_status == "fresh"
    assert projected.runtime_owner_ref == observation.owner_ref
    assert projected.runtime_location_ref == observation.location_ref
    assert projected.runtime_evidence_refs == ("evidence:heartbeat",)
    assert projected.agent_refs == ("agent:digest",)
    assert projected.health_status == "unknown"


@pytest.mark.parametrize("field", ["candidate_ref", "deployment_ref", "target_ref", "application_ref", "environment"])
def test_foreign_inventory_cannot_attach_to_a_verified_deployment(deployment, field):
    state, observation = deployment
    state.runtime_observations[observation.observation_ref] = observation.model_copy(
        update={field: "foreign:" + field},
    )
    projected = fleet(state)[0]
    assert projected.runtime_status == "unknown"
    assert projected.telemetry_status == "unknown"
    assert projected.runtime_owner_ref is None


def test_stale_inventory_never_claims_running(deployment):
    state, observation = deployment
    state.runtime_observations[observation.observation_ref] = observation.model_copy(update={
        "observed_at": utc_now() - timedelta(minutes=10),
        "expires_at": utc_now() - timedelta(minutes=5),
    })
    projected = fleet(state)[0]
    assert projected.runtime_status == "unknown"
    assert projected.telemetry_status == "stale"
    assert projected.runtime_observed_at is not None


def test_future_inventory_and_unregistered_agent_references_are_not_live(deployment):
    state, observation = deployment
    state.runtime_observations[observation.observation_ref] = observation.model_copy(update={
        "observed_at": utc_now() + timedelta(minutes=2),
        "expires_at": utc_now() + timedelta(minutes=5),
    })
    assert fleet(state)[0].runtime_status == "unknown"
    state.runtime_observations[observation.observation_ref] = observation.model_copy(
        update={"agent_refs": ("agent:foreign",)},
    )
    assert fleet(state)[0].telemetry_status == "unknown"


def test_invalid_inventory_is_rejected_before_adoption_seeding(deployment):
    state, observation = deployment
    before = dict(state.configured_runtime_observations)
    invalid = {**observation.model_dump(mode="json"), "expires_at": observation.observed_at.isoformat()}
    with pytest.raises(ValueError):
        apply_adoption_bundle(state, {"runtime_observations": [invalid]})
    assert state.configured_runtime_observations == before


def deployment_health(state):
    review = state.deployment_reviews["review:inventory"]
    stamp = utc_now()
    return HealthProjection(component_ref="component:deployment-probe", scope_ref=review.environment,
        application_ref=review.application_ref, candidate_ref=review.candidate_ref,
        target_ref=review.target_ref, deployment_ref=review.review_ref, status="healthy",
        facets={"data-path": "passed"}, observed_at=stamp - timedelta(seconds=5),
        expires_at=stamp + timedelta(minutes=5))


def test_component_health_remains_visible_without_claiming_deployment_health(deployment):
    from aigp_console_api.operations import dashboard
    state, _ = deployment
    stamp = utc_now()
    health = HealthProjection(component_ref="service:unrelated", scope_ref="environment:reference",
        status="healthy", facets={}, observed_at=stamp, expires_at=stamp + timedelta(minutes=5))
    state.health[health.component_ref] = health
    assert fleet(state)[0].health_status == "unknown"
    overview = dashboard(state, None, "fleet:read", lambda *_args: True, fleet(state))
    assert overview.health == (health,)


@pytest.mark.parametrize("field", ["application_ref", "candidate_ref", "target_ref", "deployment_ref", "scope_ref"])
def test_health_from_another_exact_binding_cannot_attach_to_deployment(deployment, field):
    state, _ = deployment
    observation = deployment_health(state).model_copy(update={field: "foreign:" + field})
    state.health[observation.component_ref] = observation
    projected = fleet(state)[0]
    assert projected.health_status == "unknown" and projected.health_observed_at is None


@pytest.mark.parametrize("timing,expected", [("fresh", "healthy"), ("expired", "stale"), ("future", "unknown"), ("before-execution", "unknown")])
def test_exact_deployment_health_requires_a_current_execution_observation(deployment, timing, expected):
    state, _ = deployment
    health = deployment_health(state)
    stamp = utc_now()
    if timing == "expired":
        health = health.model_copy(update={"observed_at": stamp - timedelta(seconds=8), "expires_at": stamp - timedelta(seconds=1)})
    elif timing == "future":
        health = health.model_copy(update={"observed_at": stamp + timedelta(seconds=1), "expires_at": stamp + timedelta(minutes=5)})
    elif timing == "before-execution":
        health = health.model_copy(update={"observed_at": stamp - timedelta(minutes=1)})
    state.health[health.component_ref] = health
    assert fleet(state)[0].health_status == expected


@pytest.mark.parametrize("execution_job_present,expected", [(False, "unknown"), (True, "healthy")])
def test_health_before_verification_requires_the_exact_execution_start(deployment, execution_job_present, expected):
    state, _ = deployment
    review = state.deployment_reviews["review:inventory"]
    if execution_job_present:
        state.jobs[review.job_ref] = ConsoleJob(job_ref=review.job_ref, kind="deployment-execute",
            requested_by_ref=review.requested_by_ref, scope_ref=review.environment, journey_ref=review.journey_ref,
            state=JobState.SUCCEEDED, created_at=review.created_at + timedelta(seconds=1), updated_at=review.updated_at)
    health = deployment_health(state).model_copy(update={"observed_at": review.created_at + timedelta(seconds=2)})
    state.health[health.component_ref] = health
    assert fleet(state)[0].health_status == expected


@pytest.mark.parametrize("missing", ["application_ref", "candidate_ref", "target_ref", "deployment_ref"])
def test_partial_deployment_health_binding_is_rejected(deployment, missing):
    state, _ = deployment
    record = deployment_health(state).model_dump(mode="json")
    record[missing] = None
    with pytest.raises(ValueError, match="bindings together"):
        HealthProjection.model_validate(record)


@pytest.mark.parametrize("route", ["/v1/execute/health?scope_ref=environment:reference",
    "/v1/operations/dashboard?application_ref=application:reference&environment=environment:reference"])
def test_shared_environment_health_reads_retain_application_authority(deployment, monkeypatch, route):
    from fastapi.testclient import TestClient

    from aigp_console_api.main import create_app
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    monkeypatch.delenv("AIGP_CONSOLE_ADOPTION_FACTORY", raising=False)
    state, _ = deployment
    own = deployment_health(state)
    foreign = own.model_copy(update={"component_ref": "component:foreign",
        "application_ref": "application:foreign", "candidate_ref": "candidate:foreign",
        "target_ref": "target:foreign", "deployment_ref": "review:foreign"})
    state.health[own.component_ref] = own
    state.health[foreign.component_ref] = foreign
    headers = {"X-AIGP-Subject": "actor:app-reader", "X-AIGP-Actions": "execute:read,fleet:read",
        "X-AIGP-Scopes": "application:reference,environment:reference"}
    response = TestClient(create_app(state)).get(route, headers=headers)
    assert response.status_code == 200
    rows = response.json()["health"] if route.startswith("/v1/operations") else response.json()
    assert [row["component_ref"] for row in rows] == [own.component_ref]
    assert "candidate:foreign" not in response.text


def test_runtime_inventory_is_worker_owned_in_hosting_template():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location("observations_host", Path(__file__).resolve().parents[2] / "infra/tools/host.py")
    hosting = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hosting)
    resources = hosting.load_planned_template()["Resources"]  # the Console API role rendered from the catalog (T3.1)
    api = resources["ConsoleApiRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    worker = resources["ConsoleWorkerRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    writable_api = next(item for item in api if item.get("Sid") == "AuthorizedCommandWrites")
    writable_worker = next(item for item in worker if "dynamodb:PutItem" in item.get("Action", []))
    assert "runtime-observations" not in writable_api["Condition"]["ForAllValues:StringEquals"]["dynamodb:LeadingKeys"]
    assert "runtime-observations" in writable_worker["Condition"]["ForAllValues:StringEquals"]["dynamodb:LeadingKeys"]
