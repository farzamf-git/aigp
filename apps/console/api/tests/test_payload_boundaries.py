"""Adversarial wire probes: rejected requests must not expose or mutate state."""

from dataclasses import replace
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from agentic_harness.shared.identity import PrincipalIdentity, PrincipalType
from aigp_console_api.adoption import apply_adoption_bundle
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.contracts import ReleaseCandidate, utc_now
from aigp_console_api.main import create_app
from aigp_console_api.providers.aws.reference import adoption_factory
from aigp_console_api.state import ConsoleState


@pytest.fixture
def wire(monkeypatch):
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    state = ConsoleState()
    apply_adoption_bundle(state, adoption_factory())
    system = state.systems["system:reference"]
    state.candidates["candidate:reference"] = ReleaseCandidate(
        candidate_ref="candidate:reference",
        release_id="release:reference",
        system_ref=system.system_ref,
        system_digest=system.digest,
        control_profile_ref=system.control_profile_ref,
        control_profile_digest=system.control_profile_digest,
        source_revision="commit:fixed",
        signature_ref="issuer:signed",
        ci_profile_ref="ci:reference@1",
        state="certified",
        evidence_refs=(),
        created_at=utc_now(),
    )
    identity = PrincipalIdentity(
        principal_type=PrincipalType.HUMAN,
        subject_key="actor:audit",
        identity_provider="local",
        security_domain_id="security-domain:reference",
    )
    principal = ConsolePrincipal(identity, frozenset({"*"}), frozenset({"*"}))
    app = create_app(state)
    holder = [principal]
    app.dependency_overrides[resolve_principal] = lambda: holder[0]
    return TestClient(app, raise_server_exceptions=False), state, holder


@pytest.mark.parametrize(
    "path,action",
    [
        ("/v1/scopes", "control:read"),
        ("/v1/control/profiles", "control:read"),
        ("/v1/build/systems", "build:read"),
        ("/v1/build/candidates", "build:read"),
        ("/v1/execute/candidates", "execute:read"),
        ("/v1/execute/targets", "execute:read"),
    ],
)
def test_list_cannot_combine_an_action_with_another_roles_scope(wire, path, action):
    client, state, holder = wire
    # The action is granted only to sandbox; reference scope belongs to a
    # different role. A union of the two sets would wrongly disclose reference.
    holder[0] = replace(
        holder[0],
        actions=frozenset({action}),
        scope_refs=frozenset(
            {"application:reference", "environment:reference", "application:sandbox"}
        ),
        action_scope_refs={action: frozenset({"application:sandbox"})},
    )
    response = client.get(path)
    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.parametrize(
    "path",
    [
        "/v1/build/systems",
        "/v1/build/candidates",
        "/v1/execute/candidates",
        "/v1/execute/targets",
    ],
)
def test_list_rejects_foreign_security_domain(wire, monkeypatch, path):
    client, state, holder = wire
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "oidc")
    holder[0] = replace(
        holder[0],
        identity=holder[0].identity.model_copy(
            update={"security_domain_id": "security-domain:foreign"}
        ),
    )
    assert client.get(path).json() == []


@pytest.mark.parametrize(
    "path",
    [
        "/v1/control/events",
        "/v1/execute/live",
        "/v1/execute/health",
        "/v1/execute/reviews",
    ],
)
def test_projection_requires_registered_scope_in_own_domain(wire, monkeypatch, path):
    client, _, _ = wire
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "oidc")
    assert client.get(path, params={"scope_ref": "scope:unregistered"}).status_code == 403


@pytest.mark.parametrize(
    "payload",
    [
        {"mode": "local", "ignored_policy_override": True},
        {"mode": "sandbox", "ignored_policy_override": True},
    ],
)
def test_unknown_command_fields_are_rejected_without_starting_work(wire, payload):
    client, state, _ = wire
    response = client.post("/v1/build/systems/system:reference/test", json=payload)
    assert response.status_code == 422
    assert state.jobs == {}


@pytest.mark.parametrize("method,path,payload,collection", [
    ("GET", "/v1/control/profiles/control:unknown@1", None, "profiles"),
    ("GET", "/v1/control/drafts/draft:unknown/effective", None, "drafts"),
    ("PATCH", "/v1/control/drafts/draft:unknown", "draft-update", "drafts"),
    ("POST", "/v1/control/drafts/draft:unknown/simulate", None, "drafts"),
    ("POST", "/v1/control/drafts/draft:unknown/impact", None, "drafts"),
    ("POST", "/v1/control/drafts/draft:unknown/activate", {"expected_digest": "sha256:" + "a" * 64}, "drafts"),
    ("POST", "/v1/build/nominations", {"candidate_ref": "candidate:unknown", "target_ref": "target:unknown"}, "targets"),
    ("POST", "/v1/build/systems/system:unknown/bind-control", {"profile_ref": "control:reference@1"}, "systems"),
    ("POST", "/v1/build/systems/system:unknown/validate", None, "systems"),
    ("POST", "/v1/build/systems/system:unknown/test", {"mode": "local"}, "systems"),
    ("POST", "/v1/build/systems/system:unknown/ci-runs", {"source_provider_ref": "repository"}, "systems"),
    ("GET", "/v1/build/ci-runs/run:unknown", None, "jobs"),
])
def test_ungranted_plane_action_is_denied_before_privileged_lookup(wire, method, path, payload, collection):
    client, state, holder = wire
    if payload == "draft-update":
        payload = {"manifest": state.profiles["control:reference@1"].model_dump(mode="json"),
                   "expected_revision": 1}
    holder[0] = replace(holder[0], actions=frozenset({"fleet:read", "evidence:query"}))

    class ForbiddenLookup(dict):
        def get(self, *args, **kwargs):
            pytest.fail("An ungranted plane action reached a privileged resource lookup")

    setattr(state, collection, ForbiddenLookup(getattr(state, collection)))
    response = client.request(method, path, json=payload,
                              headers={"Idempotency-Key": "action-boundary"})
    assert response.status_code == 403
    assert not state.jobs
    assert not state.nominations
    assert not state.approvals


@pytest.mark.parametrize("expiry", ["2020-01-01T00:00:00Z", "2030-01-01T00:00:00"])
def test_override_invalid_expiry_is_client_error_without_mutation(wire, expiry):
    client, state, _ = wire
    response = client.post(
        "/v1/execute/resilience/overrides",
        json={
            "target_ref": "target:reference",
            "routing_scope": "application:reference",
            "action": "disable",
            "reason_code": "AUDIT",
            "expires_at": expiry,
        },
        headers={"Idempotency-Key": "override-invalid"},
    )
    assert response.status_code == 422
    assert state.overrides == {}


def test_override_replay_returns_original_result_and_collision_is_rejected(wire):
    client, state, _ = wire
    payload = {
        "target_ref": "target:reference",
        "routing_scope": "application:reference",
        "action": "disable",
        "reason_code": "AUDIT",
        "expires_at": (utc_now() + timedelta(minutes=5)).isoformat(),
    }
    headers = {"Idempotency-Key": "override-once"}
    first = client.post("/v1/execute/resilience/overrides", json=payload, headers=headers)
    assert first.status_code == 200, first.text
    replay = client.post("/v1/execute/resilience/overrides", json=payload, headers=headers)
    assert replay.status_code == 200
    assert replay.json() == first.json()
    collision = client.post(
        "/v1/execute/resilience/overrides",
        json={**payload, "reason_code": "DIFFERENT"},
        headers=headers,
    )
    assert collision.status_code == 409
    assert len(state.overrides) == 1


@pytest.mark.parametrize(
    "mutation",
    [
        "duplicate-boundary",
        "node-collision",
        "duplicate-edge",
        "unknown-verifier",
        "empty-reference",
    ],
)
def test_ambiguous_or_incomplete_graph_is_rejected_at_wire_boundary(wire, mutation):
    client, state, _ = wire
    original = state.systems["system:reference"]
    payload = original.model_dump(mode="json")
    if mutation == "duplicate-boundary":
        payload["entry_boundaries"] *= 2
    elif mutation == "node-collision":
        payload["entry_boundaries"].append(payload["agents"][0]["agent_ref"])
    elif mutation == "duplicate-edge":
        payload["edges"] *= 2
    elif mutation == "unknown-verifier":
        payload["edges"][0]["verifier_agent_ref"] = "agent:absent"
    else:
        payload["agents"][0]["prompt_bundle_ref"] = ""
    response = client.post("/v1/build/systems", json=payload)
    assert response.status_code == 422
    assert state.systems["system:reference"] == original


@pytest.mark.parametrize(
    "field",
    [
        "job_ref",
        "journey_ref",
        "system_ref",
        "system_digest",
        "control_profile_ref",
        "control_profile_digest",
        "source_revision",
        "ci_profile_ref",
        "requested_by_ref",
    ],
)
def test_worker_input_tampering_never_reaches_an_adapter(wire, field):
    from aigp_console_api.services import BuildService
    from aigp_console_api.work import ConsoleWorker

    _, state, _ = wire
    commands = []

    class Dispatcher:
        def dispatch(self, *, operation, detail):
            commands.append((operation, detail))
            return "request:fixture"

    class Adapter:
        def certify(self, *args):
            raise AssertionError("Tampered worker payload reached a provider")

    from aigp_console_api.operations import save_build_setup
    from aigp_console_api.operations_contracts import BuildSetupUpdate
    save_build_setup(state, state.systems["system:reference"], BuildSetupUpdate.model_validate({
        "expected_version":0,"use_case":"Fixture digest","owner_ref":"owner:fixture","runtime_ref":"runtime:python@1",
        "sdk_ref":"sdk:aigp-python@0.2.1","orchestration_ref":"orchestration:reference-digest@1","identity_ref":"identity:worker@1",
        "required_gate_refs":["ci:reference@1"],"evaluation_profile_refs":["evaluation:reference@1"]}), "actor:audit")
    job, _ = BuildService(state, dispatcher=Dispatcher()).submit_ci(
        "system:reference",
        requested_by_ref="actor:audit",
        source_revision="commit:fixed",
        idempotency_key="ci:tamper",
    )
    operation, detail = commands[0]
    before = repr(state)
    altered = {**detail, field: "tampered"}
    with pytest.raises((ValueError, RuntimeError)):
        ConsoleWorker(state, Adapter()).handle(operation, altered)
    assert repr(state) == before
    assert state.jobs[job.job_ref].state.value == "queued"


def test_control_activation_cannot_partially_commit_after_a_transaction_conflict(wire):
    from fastapi import HTTPException

    from aigp_console_api.services import ControlService

    _, state, _ = wire
    profile = state.profiles["control:reference@1"].model_copy(update={"version": 2})
    service = ControlService(state)
    draft = service.create_draft(profile)
    before = repr(state)

    def conflicting(records):
        assert {item[0] for item in records} == {
            "profiles",
            "activations",
            "drafts",
            "control_events",
            "governance_fences",
        }
        raise HTTPException(409, "Simulated concurrent edit")

    state.persist_transaction = conflicting
    with pytest.raises(HTTPException):
        service.activate(
            draft.draft_ref,
            expected_digest=draft.effective_digest,
            activated_by_ref="actor:audit",
            authorization_decision_ref="auth:fixture",
        )
    state.persist_transaction = None
    assert repr(state) == before
    assert profile.ref not in state.profiles


def test_inheritance_cannot_silently_claim_an_effective_profile(wire):
    from fastapi import HTTPException

    from aigp_console_api.services import ControlService

    _client, state, _ = wire
    child = state.profiles["control:reference@1"].model_copy(
        update={"version": 2, "parent_profile_refs": ("control:reference@1",)}
    )
    # A child in its parent's own scope is not a spoke (CTL-2): refused before any draft exists.
    with pytest.raises(HTTPException) as refused:
        ControlService(state).create_draft(child)
    assert refused.value.status_code == 422
    assert state.activations["application:reference"].profile_ref == "control:reference@1"


@pytest.mark.parametrize("header", ["-1", "garbage", "1.5"])
def test_invalid_stream_cursor_is_rejected(wire, header):
    from aigp_console_api.services import BuildService

    client, state, _ = wire
    job = BuildService(state).test("system:reference", requested_by_ref="actor:audit")
    assert (
        client.get(f"/v1/jobs/{job.job_ref}/stream", headers={"Last-Event-ID": header}).status_code
        == 400
    )


@pytest.mark.parametrize("key", ["", "x" * 513])
def test_invalid_idempotency_header_cannot_create_a_command(wire, key):
    client, state, _ = wire
    response = client.post(
        "/v1/execute/deployment-reviews",
        json={"candidate_ref": "candidate:reference", "target_ref": "target:reference"},
        headers={"Idempotency-Key": key},
    )
    assert response.status_code == 422
    assert not state.jobs


@pytest.mark.parametrize(
    "field,value",
    [
        ("environment", "environment:other"),
        ("entry_boundaries", ("boundary:http", "boundary:unsupported")),
        ("output_contract_refs", ("contract:unsupported",)),
        ("evaluation_profile_refs", ("evaluation:unsupported",)),
        ("runtime_requirements", ("runtime:unsupported",)),
    ],
)
def test_reference_ci_does_not_ignore_declared_composition_fields(wire, field, value):
    from aigp_console_api.providers.aws.reference import ReferenceWorker

    _, state, _ = wire
    system = state.systems["system:reference"].model_copy(update={field: value})
    state.systems[system.system_ref] = system
    detail = {
        "system_ref": system.system_ref,
        "system_digest": system.digest,
        "control_profile_digest": system.control_profile_digest,
    }
    with pytest.raises(ValueError, match="unsupported composition"):
        object.__new__(ReferenceWorker).certify(state, None, detail)


@pytest.mark.parametrize(
    "field,value",
    [
        ("policy_profile_refs", ("policy:unsupported",)),
        ("contract_profile_refs", ("contracts:unsupported",)),
        ("guardrail_profile_refs", ("guardrail:unsupported",)),
        ("identity_profile_ref", "identity:unsupported"),
        ("observability_profile_ref", "observability:unsupported"),
        ("mode", "log_only"),
    ],
)
def test_reference_ci_does_not_certify_unimplemented_governance_bindings(wire, field, value):
    from aigp_console_api.providers.aws.reference import ReferenceWorker

    _, state, _ = wire
    profile_type = type(state.profiles["control:reference@1"])
    profile = profile_type.model_validate(
        {**state.profiles["control:reference@1"].model_dump(mode="json"), field: value}
    )
    state.profiles[profile.ref] = profile
    system = state.systems["system:reference"].model_copy(
        update={"control_profile_digest": profile.digest}
    )
    state.systems[system.system_ref] = system
    state.activations[system.application_ref] = state.activations[
        system.application_ref
    ].model_copy(update={"digest": profile.digest})
    # This probe targets the reference adopter's supported policies, after an
    # administrator has chosen a different enterprise baseline.
    state.governance.clear()
    detail = {
        "system_ref": system.system_ref,
        "system_digest": system.digest,
        "control_profile_digest": system.control_profile_digest,
        "ci_profile_ref": profile.ci_profile_ref,
    }
    with pytest.raises(ValueError, match="unsupported governance bindings"):
        object.__new__(ReferenceWorker).certify(state, None, detail)


def test_local_validation_and_ci_have_real_inspectable_evidence(wire):
    from aigp_console_api.services import BuildService

    client, state, _ = wire
    service = BuildService(state)
    job = service.test("system:reference", requested_by_ref="actor:audit")
    assert job.kind == "build-validation"
    proof = client.get("/v1/execute/evidence", params={"journey_ref": job.journey_ref})
    assert proof.status_code == 200
    assert {item["evidence_ref"] for item in proof.json()} == set(job.evidence_refs)
    assert proof.json()[0]["attributes"]["valid"] is True
    # This probe intentionally exercises the backward-compatible, unregistered
    # adopter composition-only path; registered delivery gates have separate tests.
    state.configured_build_choices.clear()
    ci, candidate = service.submit_ci(
        "system:reference",
        requested_by_ref="actor:audit",
        source_revision="commit:fixed",
        idempotency_key="ci:evidence",
    )
    # system:reference requires evaluation:reference@1, which the local path cannot run: submitted, not certified.
    assert candidate.state == "submitted" and ci.terminal_outcome == "submitted"
    assert ci.evidence_refs and all(ref in state.evidence for ref in ci.evidence_refs)


@pytest.mark.parametrize("reference", ["system:opaque/path", "system:中文 🧪?query#fragment%value"])
def test_opaque_system_references_round_trip_through_encoded_paths(wire, reference):
    from urllib.parse import quote

    client, state, _ = wire
    manifest = state.systems["system:reference"].model_dump(mode="json")
    manifest["system_ref"] = reference
    saved = client.post("/v1/build/systems", json=manifest)
    assert saved.status_code == 201
    path = "/v1/build/systems/" + quote(reference, safe="")
    assert client.get(path).json() == saved.json()
    assert client.post(path + "/validate").status_code == 200
    assert (
        client.post(
            path + "/bind-control", json={"profile_ref": manifest["control_profile_ref"]}
        ).status_code
        == 200
    )


def test_opaque_profile_reference_round_trips_and_retains_real_audit_event(wire):
    from urllib.parse import quote

    client, state, _ = wire
    manifest = state.profiles["control:reference@1"].model_dump(mode="json")
    manifest.update(profile_id="control:opaque/path 中文", version=2)
    draft = client.post("/v1/control/drafts", json=manifest).json()
    response = client.post(
        f"/v1/control/drafts/{draft['draft_ref']}/activate",
        json={"expected_digest": draft["effective_digest"]},
    )
    assert response.status_code == 200
    activation = response.json()
    assert all(ref in state.control_events for ref in activation["evidence_refs"])
    path = "/v1/control/profiles/" + quote(activation["profile_ref"], safe="")
    assert client.get(path).json() == manifest
    assert (
        client.post(path + "/rollback", json={"scope_ref": "application:reference"}).status_code
        == 200
    )


@pytest.mark.parametrize("missing_action", ["execute:read", "evidence:query"])
def test_deployment_jobs_and_evidence_require_both_application_and_environment_grants(
    wire, missing_action
):
    from aigp_console_api.work import ReviewService

    client, state, holder = wire

    class Dispatcher:
        def dispatch(self, **kwargs):
            return "provider:fixture"

    review = ReviewService(state, Dispatcher()).prepare(
        "candidate:reference", "target:reference", "actor:audit", "scope:review"
    )
    both = frozenset({"application:reference", "environment:reference"})
    holder[0] = replace(
        holder[0],
        actions=frozenset({"execute:read", "evidence:query"}),
        scope_refs=both,
        action_scope_refs={
            "execute:read": frozenset({"environment:reference"})
            if missing_action == "execute:read"
            else both,
            "evidence:query": frozenset({"environment:reference"})
            if missing_action == "evidence:query"
            else both,
        },
    )
    assert (
        client.get("/v1/execute/evidence", params={"journey_ref": review.journey_ref}).status_code
        == 403
    )
    if missing_action == "execute:read":
        assert client.get("/v1/jobs").json() == []
        for suffix in ["", "/events", "/stream"]:
            assert client.get(f"/v1/jobs/{review.job_ref}{suffix}").status_code == 403


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity", "1e999"])
def test_nonfinite_numeric_input_is_a_serializable_client_error(wire, number):
    client, state, _ = wire
    payload = (
        state.profiles["control:reference@1"]
        .model_dump_json()
        .replace('"version":1', '"version":' + number)
    )
    before = repr(state)
    response = client.post(
        "/v1/control/drafts", content=payload, headers={"Content-Type": "application/json"}
    )
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list)
    assert repr(state) == before


def test_hosted_storage_counts_utf8_bytes_without_narrowing_neutral_reference_models(wire):
    from fastapi import HTTPException

    from aigp_console_api.providers.aws.state import DynamoModelMap

    client, state, _ = wire
    original = state.systems["system:reference"]
    long_ref = "🧪" * 257
    # The reference is valid for a different provider, but cannot fit a DynamoDB
    # sort key. A read-only live GetItem probe confirmed the same byte boundary.
    assert original.model_copy(update={"system_ref": long_ref}).system_ref == long_ref

    class Table:
        def get_item(self, **kwargs):
            return {}
        def put_item(self, **kwargs):
            raise AssertionError("Oversized key reached provider I/O")

    mapping = DynamoModelMap(Table(), kind="systems", model=type(original))
    mapping.validate_key("🧪" * 256)
    for operation in [
        lambda: mapping.get(long_ref),
        lambda: mapping.__setitem__(long_ref, original),
        lambda: mapping.put_if_absent(long_ref, original),
        lambda: mapping.put_if_version(long_ref, original, expected_version=1),
        lambda: mapping.__delitem__(long_ref),
    ]:
        with pytest.raises(HTTPException) as rejected:
            operation()
        assert rejected.value.status_code == 422
    state.systems = mapping
    manifest = original.model_dump(mode="json")
    manifest["system_ref"] = long_ref
    assert client.post("/v1/build/systems", json=manifest).status_code == 422


def test_a_returned_failed_worker_projection_cannot_be_reported_as_success(wire):
    from aigp_console_api.work import ConsoleWorker, ReviewService

    _, state, _ = wire
    commands = []

    class Dispatcher:
        def dispatch(self, *, operation, detail):
            commands.append((operation, detail))
            return "provider:fixture"

    class Adapter:
        def prepare(self, state, review):
            return review.model_copy(update={"state": "failed"})

    review = ReviewService(state, Dispatcher()).prepare(
        "candidate:reference", "target:reference", "actor:audit", "outcome:review")
    with pytest.raises(ValueError, match="required reviewed outcome"):
        ConsoleWorker(state, Adapter()).handle(*commands[0])
    job = state.jobs[review.job_ref]
    assert job.state.value == "failed"
    assert state.deployment_reviews[review.review_ref].state == "failed"
    proof = state.evidence[job.evidence_refs[-1]]
    assert proof.outcome == "failed"
    assert proof.attributes["reason_code"] == "ADOPTER_CHECK_FAILED"


@pytest.mark.parametrize("field", [
    "system_ref", "system_digest", "control_profile_ref", "control_profile_digest",
    "source_revision", "ci_profile_ref",
])
def test_worker_candidate_must_preserve_every_submitted_binding(wire, field):
    from aigp_console_api.services import BuildService
    from aigp_console_api.work import ConsoleWorker

    _, state, _ = wire
    commands = []

    class Dispatcher:
        def dispatch(self, *, operation, detail):
            commands.append((operation, detail))
            return "provider:fixture"

    class Adapter:
        def certify(self, state, job, detail):
            candidate = state.candidates["candidate:reference"]
            values = {name: detail[name] for name in (
                "system_ref", "system_digest", "control_profile_ref",
                "control_profile_digest", "source_revision", "ci_profile_ref",
            )}
            values.update(candidate_ref="candidate:invalid-result")
            values[field] = "different"
            return candidate.model_copy(update=values)

    from aigp_console_api.operations import save_build_setup
    from aigp_console_api.operations_contracts import BuildSetupUpdate
    save_build_setup(state, state.systems["system:reference"], BuildSetupUpdate.model_validate({
        "expected_version":0,"use_case":"Fixture digest","owner_ref":"owner:fixture","runtime_ref":"runtime:python@1",
        "sdk_ref":"sdk:aigp-python@0.2.1","orchestration_ref":"orchestration:reference-digest@1","identity_ref":"identity:worker@1",
        "required_gate_refs":["ci:reference@1"],"evaluation_profile_refs":["evaluation:reference@1"]}), "actor:audit")
    job, _ = BuildService(state, dispatcher=Dispatcher()).submit_ci(
        "system:reference", requested_by_ref="actor:audit",
        source_revision="commit:fixed", idempotency_key="ci:result-binding",
    )
    with pytest.raises(ValueError, match="submitted composition"):
        ConsoleWorker(state, Adapter()).handle(*commands[0])
    assert state.jobs[job.job_ref].state.value == "failed"
    assert "candidate:invalid-result" not in state.candidates
    assert state.evidence[state.jobs[job.job_ref].evidence_refs[-1]].outcome == "failed"


def test_bounded_edge_cannot_hide_an_unbounded_parallel_cycle(wire):
    from aigp_console_api.contracts import AgenticSystemManifest
    from aigp_console_api.services import BuildService

    _, state, _ = wire
    system = state.systems["system:reference"]
    edge = system.edges[0]
    source, target = edge.source_ref, edge.target_ref
    system = AgenticSystemManifest.model_validate(system.model_copy(update={"edges": (
        edge.model_copy(update={"edge_ref": "edge:bounded", "max_iterations": 2,
                                "termination_condition_ref": "termination:fixture"}),
        edge.model_copy(update={"edge_ref": "edge:unbounded"}),
        edge.model_copy(update={"edge_ref": "edge:back", "source_ref": target,
                                "target_ref": source}),
    )}).model_dump(mode="json"))
    findings = BuildService._cycle_findings(system)
    assert [item.code for item in findings] == ["UNBOUNDED_CYCLE"]
    bounded_cycle = system.model_copy(update={"edges": (system.edges[0], system.edges[2])})
    assert not BuildService._cycle_findings(bounded_cycle)


def test_large_acyclic_composition_validation_does_not_depend_on_python_recursion_limit(wire):
    from aigp_console_api.contracts import AgenticSystemManifest
    from aigp_console_api.services import BuildService

    _, state, _ = wire
    system = state.systems["system:reference"]
    agent, edge = system.agents[0], system.edges[0]
    nodes = tuple(f"agent:{index}" for index in range(1500))
    system = AgenticSystemManifest.model_validate(system.model_copy(update={
        "agents": tuple(agent.model_copy(update={"agent_ref": ref}) for ref in nodes),
        "edges": tuple(edge.model_copy(update={
            "edge_ref": f"edge:{index}", "source_ref": source, "target_ref": target,
        }) for index, (source, target) in enumerate(zip(nodes, nodes[1:], strict=False))),
        "entry_boundaries": (),
    }).model_dump(mode="json"))
    assert not BuildService._cycle_findings(system)


def test_api_binds_ci_to_an_adopter_resolved_source_revision(wire, monkeypatch):
    import aigp_console_api.main as module

    client, state, _ = wire
    commands = []

    class Dispatcher:
        def dispatch(self, *, operation, detail):
            commands.append(detail)
            return "provider:fixture"

    monkeypatch.setattr(module, "dispatcher_from_environment", lambda: Dispatcher())
    # The existing app already holds its dispatcher; inject through its stateful
    # service constructor used on a separately created transport boundary.
    from fastapi.testclient import TestClient

    from aigp_console_api.auth import resolve_principal
    from aigp_console_api.main import create_app
    from aigp_console_api.operations import save_build_setup
    from aigp_console_api.operations_contracts import BuildSetupUpdate
    save_build_setup(state, state.systems["system:reference"], BuildSetupUpdate.model_validate({
        "expected_version":0,"use_case":"Fixture digest","owner_ref":"owner:fixture","runtime_ref":"runtime:python@1",
        "sdk_ref":"sdk:aigp-python@0.2.1","orchestration_ref":"orchestration:reference-digest@1","identity_ref":"identity:worker@1",
        "required_gate_refs":["ci:reference@1"],"evaluation_profile_refs":["evaluation:reference@1"]}), "actor:audit")
    state.source_revisions["repository"] = "commit:adopter-resolved"
    app = create_app(state)
    app.dependency_overrides[resolve_principal] = client.app.dependency_overrides[resolve_principal]
    response = TestClient(app).post("/v1/build/systems/system:reference/ci-runs",
        json={"source_provider_ref": "repository"}, headers={"Idempotency-Key": "source:resolved"})
    assert response.status_code == 200
    assert commands[0]["source_revision"] == "commit:adopter-resolved"


def test_unconfigured_hosted_source_cannot_create_a_ci_command(wire, monkeypatch):
    client, state, holder = wire
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "oidc")
    for ref, scope in list(state.scopes.items()):
        state.scopes[ref] = scope.model_copy(
            update={"security_domain_ref": holder[0].identity.security_domain_id})
    before = repr(state)
    response = client.post("/v1/build/systems/system:reference/ci-runs",
        json={"source_provider_ref": "unconfigured"}, headers={"Idempotency-Key": "source:unknown"})
    assert response.status_code == 422
    assert repr(state) == before
