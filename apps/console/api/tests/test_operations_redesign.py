"""Operational projections, proposal trust boundaries and delivery gate enforcement."""
import json
from datetime import timedelta

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from agentic_harness.shared.identity import PrincipalIdentity, PrincipalType
from aigp_console_api import assistant, operations
from aigp_console_api.adoption import apply_adoption_bundle
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.contracts import (
    EvidenceProjection,
    HealthProjection,
    ReviewProjection,
    ScopeRef,
    utc_now,
)
from aigp_console_api.enterprise import nominate
from aigp_console_api.main import create_app
from aigp_console_api.operations_contracts import (
    AssistantRequest,
    BuildSetupUpdate,
    ResourceInstance,
)
from aigp_console_api.providers.aws.reference import adoption_factory
from aigp_console_api.services import BuildService
from aigp_console_api.state import ConsoleState
from aigp_console_api.work import ConsoleWorker

HEADERS = {"X-AIGP-Subject": "actor:test", "X-AIGP-Actions": "*", "X-AIGP-Scopes": "*"}
APP = "application:reference"
ENV = "environment:reference"


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    monkeypatch.setenv("AIGP_CONSOLE_SOURCE_REVISION", "commit:test")
    monkeypatch.delenv("AIGP_CONSOLE_ADOPTION_FACTORY", raising=False)
    monkeypatch.delenv("AIGP_CONSOLE_ASSISTANT_MODEL_ID", raising=False)
    monkeypatch.delenv("AIGP_CONSOLE_HITL_RESOLVER", raising=False)
    monkeypatch.setenv("AIGP_CONSOLE_REVIEWER_POOLS", json.dumps({APP: ["subject:actor:test"]}))
    state = ConsoleState()
    apply_adoption_bundle(state, adoption_factory())
    return state, TestClient(create_app(state))


def setup_payload(**changes):
    return {"expected_version": 0, "use_case": "Deterministic text digest", "owner_ref": "team:platform",
        "runtime_ref": "runtime:python@1", "sdk_ref": "sdk:aigp-python@0.2.1",
        "orchestration_ref": "orchestration:reference-digest@1", "identity_ref": "identity:worker@1",
        "budget_profile_ref": None, "required_gate_refs": ["ci:reference@1", "reference.contract"],
        "evaluation_profile_refs": ["evaluation:reference@1"], **changes}


def seed_review(state, **changes):
    review = ReviewProjection(review_ref="human:test", scope_ref=APP, state="pending", task_type="release-exception",
        created_at=utc_now(), expires_at=utc_now() + timedelta(minutes=5), payload_ref="payload:review", **changes)
    state.reviews[review.review_ref] = review
    return review


def test_dashboard_groups_canonical_owners_and_never_claims_bindings_running(configured):
    state, client = configured
    state.health["component:stale"] = HealthProjection(component_ref="component:stale", scope_ref=ENV, status="healthy",
        facets={}, observed_at=utc_now()-timedelta(minutes=10), expires_at=utc_now()-timedelta(minutes=1))
    result = client.get(f"/v1/operations/dashboard?application_ref={APP}&environment={ENV}", headers=HEADERS)
    assert result.status_code == 200
    payload = result.json()
    assert [group["group_id"] for group in payload["groups"]] == ["core", "shared", "governance", "control_plane", "execution", "delivery"]
    bindings = [instance for group in payload["groups"] for instance in group["instances"]]
    assert bindings and all(item["instance_kind"] == "configured-binding" and item["status"] == "configured" for item in bindings)
    assert payload["fleet"] == [] and payload["cost_status"] == "unavailable" and payload["model_status"] == "configured"
    assert payload["health"][0]["status"] == "unknown"
    assert payload["health"][0]["reason_codes"] == ["observation-expired"]
    assert all(item["cost"] is None and item["owner_ref"] is None for item in bindings)
    resource = client.get("/v1/operations/resources/" + bindings[0]["resource_ref"], headers=HEADERS).json()
    assert resource["trace_status"] == resource["log_status"] == "unavailable"


def test_operations_explicit_scope_and_resource_detail_do_not_leak_foreign_inventory(configured):
    state, client = configured
    state.scopes["application:foreign"] = ScopeRef(scope_type="application", safe_ref="application:foreign", display_name="Foreign",
        security_domain_ref="security-domain:local", environment=ENV)
    state.configured_resources["resource:foreign"] = ResourceInstance(resource_ref="resource:foreign", capability="gateway",
        group_id="control_plane", label="Private gateway", application_ref="application:foreign", environment=ENV,
        instance_kind="registered-resource", status="unknown", status_source="adopter-inventory")
    headers = {**HEADERS, "X-AIGP-Actions": "fleet:read", "X-AIGP-Scopes": f"{APP},{ENV}"}
    response = client.get(f"/v1/operations/dashboard?application_ref={APP}", headers=headers)
    assert "Private gateway" not in response.text
    assert client.get("/v1/operations/resources/resource:foreign", headers=headers).status_code == 404
    assert client.get("/v1/operations/dashboard?application_ref=application:foreign", headers=headers).status_code == 403
    assert client.get(f"/v1/operations/dashboard?application_ref={APP}", headers={**HEADERS, "X-AIGP-Actions": "build:edit"}).status_code == 403


def test_scope_pairs_cannot_be_union_escalated_in_resource_control_events(configured):
    state, client = configured
    from aigp_console_api.contracts import ControlEvent
    profile = next(iter(state.profiles.values()))
    state.control_events["event:secret"] = ControlEvent(event_ref="event:secret", scope_ref=APP, profile_ref=profile.ref,
        action="activate", actor_ref="actor:secret", authorization_decision_ref="auth:secret", observed_at=utc_now())
    principal = ConsolePrincipal(identity=PrincipalIdentity(principal_type=PrincipalType.HUMAN, subject_key="actor:split",
        identity_provider="local", security_domain_id="security-domain:local"),
        actions=frozenset({"fleet:read", "control:read"}), scope_refs=frozenset({APP, ENV, "application:foreign"}),
        action_scope_refs={"fleet:read": frozenset({APP, ENV}), "control:read": frozenset({"application:foreign"})})
    client.app.dependency_overrides[resolve_principal] = lambda: principal
    payload = client.get(f"/v1/operations/dashboard?application_ref={APP}").json()
    ref = next(row["resource_ref"] for group in payload["groups"] for row in group["instances"] if row["label"].startswith("identity:"))
    result = client.get("/v1/operations/resources/"+ref).json()
    assert result["control_events"] == []


def test_build_setup_cas_unknown_choices_and_inherited_requirements(configured):
    state, client = configured
    route = "/v1/build/systems/system:reference/setup"
    projection = client.get(route, headers=HEADERS).json()
    assert projection["setup"] is None and projection["configuration_status"] == "registered"
    assert client.put(route, json=setup_payload(runtime_ref="runtime:invented@1"), headers=HEADERS).status_code == 422
    assert client.put(route, json=setup_payload(required_gate_refs=[]), headers=HEADERS).status_code == 422
    assert client.put(route, json=setup_payload(evaluation_profile_refs=[]), headers=HEADERS).status_code == 422
    assert client.put(route, json=setup_payload(required_gate_refs=["ci:reference@1", "ci:reference@1"]), headers=HEADERS).status_code == 422
    saved = client.put(route, json=setup_payload(), headers=HEADERS)
    assert saved.status_code == 200 and saved.json()["setup"]["version"] == 1
    assert client.put(route, json=setup_payload(), headers=HEADERS).status_code == 409
    assert client.put(route, json=setup_payload(expected_version=1), headers={**HEADERS, "X-AIGP-Actions": "fleet:read"}).status_code == 403
    # Composition-only local certification is not proof that selected gates ran.
    ci = client.post("/v1/build/systems/system:reference/ci-runs", json={"source_provider_ref":"repository"},
                     headers={**HEADERS,"Idempotency-Key":"ci:selected"})
    assert ci.status_code == 503 and not state.candidates


class Dispatcher:
    def __init__(self):
        self.commands = []
    def dispatch(self, *, operation, detail):
        self.commands.append((operation, detail))
        return "provider:queued"


@pytest.mark.parametrize("defect", ["missing-digest", "missing-gate", "failed-eval", "foreign-journey", "stale-setup", None])
def test_selected_ci_gates_require_exact_bound_passed_worker_evidence(configured, defect):
    state, _ = configured
    system = state.systems["system:reference"]
    projection = operations.save_build_setup(state, system, BuildSetupUpdate.model_validate(setup_payload()), "actor:builder")
    setup = projection.setup
    dispatcher = Dispatcher()
    job, candidate = BuildService(state, dispatcher=dispatcher).submit_ci(system.system_ref, requested_by_ref="actor:builder",
        source_revision="commit:test", idempotency_key="ci:setup")
    assert candidate is None
    command = dispatcher.commands[0]
    assert command[1]["build_setup_digest"] == setup.digest
    if defect == "stale-setup":
        state.build_setups[system.system_ref] = setup.model_copy(update={"digest": "sha256:"+"f"*64})
    class Adapter:
        def certify(self, state, job, detail):
            from aigp_console_api.contracts import ReleaseCandidate
            refs = []
            for field, values in (("gate_ref", setup.required_gate_refs), ("evaluation_profile_ref", setup.evaluation_profile_refs)):
                for value in values:
                    if defect == "missing-gate" and value == "reference.contract":
                        continue
                    ref = "evidence:" + str(len(refs))
                    state.evidence[ref] = EvidenceProjection(evidence_ref=ref, journey_ref="journey:foreign" if defect == "foreign-journey" else job.journey_ref,
                        category="Selected check", outcome="failed" if defect == "failed-eval" and field == "evaluation_profile_ref" else "passed",
                        producer="adopter:fixture", observed_at=utc_now(), attributes={field:value,"build_setup_digest":setup.digest})
                    refs.append(ref)
            return ReleaseCandidate(candidate_ref="candidate:setup", release_id="release:setup", system_ref=system.system_ref,
                system_digest=system.digest, control_profile_ref=system.control_profile_ref, control_profile_digest=system.control_profile_digest,
                source_revision="commit:test", signature_ref="signature:fixture", ci_profile_ref="ci:reference@1", state="certified",
                evidence_refs=tuple(refs), created_at=utc_now(), build_setup_digest=None if defect == "missing-digest" else setup.digest)
    if defect:
        with pytest.raises(ValueError, match="setup|gates|evaluations"):
            ConsoleWorker(state, Adapter()).handle(*command)
        assert state.candidates == {} and state.jobs[job.job_ref].state == "failed"
    else:
        ConsoleWorker(state, Adapter()).handle(*command)
        assert state.candidates["candidate:setup"].build_setup_digest == setup.digest
        assert state.jobs[job.job_ref].state == "succeeded"
        state.build_setups[system.system_ref] = setup.model_copy(update={"digest": "sha256:"+"f"*64})
        with pytest.raises(HTTPException) as denied:
            nominate(state, "candidate:setup", "target:reference", "actor:builder", "nomination:stale")
        assert denied.value.status_code == 409


def test_hitl_requires_authority_fresh_review_and_real_adapter(configured, monkeypatch):
    state, client = configured
    review = seed_review(state)
    inventory = client.get(f"/v1/operations/hitl?application_ref={APP}", headers=HEADERS).json()
    assert inventory[0]["resolution_status"] == "unavailable" and not inventory[0]["can_decide"]
    request = {"expected_digest": inventory[0]["digest"], "decision":"approve", "reason":"Reviewed the request"}
    route = "/v1/operations/hitl/human:test/decisions"
    headers = {**HEADERS,"Idempotency-Key":"human:1"}
    assert client.post(route, json=request, headers={**headers,"X-AIGP-Actions":"fleet:read"}).status_code == 403
    assert client.post(route, json=request, headers=headers).status_code == 503
    assert state.reviews[review.review_ref].state == "pending" and not state.worker_documents
    monkeypatch.setenv("AIGP_CONSOLE_HITL_RESOLVER", "fixture:resolver")
    class Resolver:
        calls = 0
        def resolve(self, **kwargs):
            self.calls += 1
            updated = kwargs["review"].model_copy(update={"state":"approved"})
            state.reviews[updated.review_ref] = updated
            return updated
    resolver = Resolver()
    monkeypatch.setattr(operations,"load_extension",lambda _:resolver)
    assert client.post(route,json={**request,"expected_digest":"sha256:"+"0"*64},headers=headers).status_code == 409
    first = client.post(route,json=request,headers=headers)
    assert first.status_code == 200 and first.json()["state"] == "resolved"
    assert client.post(route,json=request,headers=headers).json() == first.json()
    assert resolver.calls == 1 and state.reviews[review.review_ref].state == "approved"


def test_assistant_role_scope_output_and_fallback_are_enforced(configured, monkeypatch):
    state, client = configured
    base = {"section":"control","application_ref":APP,"message":"Set this up safely"}
    assert client.post("/v1/assistant/proposals",json=base,headers={**HEADERS,"X-AIGP-Actions":"fleet:read"}).status_code == 403
    assert client.post("/v1/assistant/proposals",json={**base,"application_ref":"application:foreign"},headers=HEADERS).status_code == 403
    assert client.post("/v1/assistant/proposals",json={**base,"context":{"grant":"*"}},headers=HEADERS).status_code == 422
    guided = client.post("/v1/assistant/proposals",json=base,headers=HEADERS).json()
    assert guided["source"] == "guided" and guided["applies_automatically"] is False
    monkeypatch.setenv("AIGP_CONSOLE_ASSISTANT_REGION","us-west-2")
    captured = []
    class Provider:
        def __init__(self,*_args,observation=None,state=None): pass
        def propose(self,**kwargs):
            captured.append(kwargs)
            return assistant.AssistantResponse(summary="MODEL CLAIM MUST NOT SURVIVE", recommendations=("x",),
                                                proposed_configuration={"scope_ref":"application:foreign"})
    monkeypatch.setattr(assistant,"BedrockAssistantProvider",Provider)
    result = client.post("/v1/assistant/proposals",json=base,headers=HEADERS).json()
    assert result["source"] == "guided" and result["summary"] != "MODEL CLAIM MUST NOT SURVIVE"
    assert result["proposed_configuration"] == {} and "invalid proposal" in result["limitation"]
    assert captured[0]["context"]["application_ref"] == APP
    read = client.post("/v1/assistant/proposals",json={**base,"section":"health"},headers=HEADERS).json()
    assert read["can_apply"] is False
    assert captured[-1]["context"]["observations"]["cost_status"] == "unavailable"


def test_assistant_does_not_allow_invented_choices_or_weakened_required_evaluations(configured):
    state, _ = configured
    context = assistant.assistant_context(state, AssistantRequest(section="build",application_ref=APP,message="configure"))
    for patch in ({"runtime_ref":"runtime:invented"},{"required_gate_refs":[]},{"evaluation_profile_refs":[]}):
        with pytest.raises(ValueError):
            assistant.safe_patch(assistant.AssistantResponse(summary="Proposal",recommendations=(),proposed_configuration=patch),context)


def test_registered_build_choices_cannot_bypass_setup_by_posting_ci_directly(configured):
    state, client = configured
    response = client.post("/v1/build/systems/system:reference/ci-runs", json={"source_provider_ref":"repository"},
                           headers={**HEADERS,"Idempotency-Key":"ci:bypass"})
    assert response.status_code == 409 and "Apply registered Build setup" in response.text
    assert not state.jobs and not state.candidates and not state.worker_documents


@pytest.mark.parametrize("field,replacement", [("sdk_refs",()),("orchestration_refs",()),("runtime_refs",()),("identity_refs",()),("gate_refs",())])
def test_ci_revalidates_choices_changed_after_setup(configured, field, replacement):
    state, _ = configured
    system = state.systems["system:reference"]
    operations.save_build_setup(state, system, BuildSetupUpdate.model_validate(setup_payload()), "actor:builder")
    state.configured_build_choices[APP] = state.configured_build_choices[APP].model_copy(update={field:replacement})
    with pytest.raises(HTTPException) as rejected:
        BuildService(state,dispatcher=Dispatcher()).submit_ci(system.system_ref, requested_by_ref="actor:builder",
            source_revision="commit:test",idempotency_key="ci:changed-choice")
    assert rejected.value.status_code == 422 and not state.jobs


def test_nomination_revalidates_retired_build_choices_and_inherited_budget(configured):
    from aigp_console_api.contracts import ReleaseCandidate
    from aigp_console_api.enterprise import assert_candidate_governance
    state, _ = configured
    system = state.systems["system:reference"]
    setup = operations.save_build_setup(state, system, BuildSetupUpdate.model_validate(setup_payload()), "actor:builder").setup
    candidate = ReleaseCandidate(candidate_ref="candidate:choices", release_id="release:choices", system_ref=system.system_ref,
        system_digest=system.digest, control_profile_ref=system.control_profile_ref, control_profile_digest=system.control_profile_digest,
        source_revision="commit:test", signature_ref="signature:fixture", ci_profile_ref="ci:reference@1", state="certified",
        evidence_refs=(), created_at=utc_now(), build_setup_digest=setup.digest)
    state.candidates[candidate.candidate_ref] = candidate
    assert_candidate_governance(state, candidate.candidate_ref)
    state.configured_build_choices[APP] = state.configured_build_choices[APP].model_copy(update={"runtime_refs": ()})
    with pytest.raises(HTTPException) as rejected:
        nominate(state, candidate.candidate_ref, "target:reference", "actor:builder", "nomination:retired-choice")
    assert rejected.value.status_code == 422 and not state.nominations


@pytest.mark.parametrize("defect", ["foreign-ref", "foreign-scope", "other-task", "other-payload", "wrong-state", "not-persisted"])
def test_hitl_rejects_spoofed_or_unpersisted_adopter_decisions(configured, monkeypatch, defect):
    state, client = configured
    review = seed_review(state)
    monkeypatch.setenv("AIGP_CONSOLE_HITL_RESOLVER", "fixture:resolver")
    class Resolver:
        def resolve(self, **kwargs):
            fields = {"state": "approved"}
            fields.update({
                "foreign-ref": {"review_ref": "human:foreign"},
                "foreign-scope": {"scope_ref": "application:foreign"},
                "other-task": {"task_type": "other-task"},
                "other-payload": {"payload_ref": "payload:foreign"},
                "wrong-state": {"state": "rejected"},
            }.get(defect, {}))
            result = kwargs["review"].model_copy(update=fields)
            if defect != "not-persisted":
                state.reviews[result.review_ref] = result
            return result
    monkeypatch.setattr(operations, "load_extension", lambda _: Resolver())
    payload = {"expected_digest": operations._digest(review.model_dump(mode="json")),
               "decision": "approve", "reason": "Verified decision"}
    result = client.post("/v1/operations/hitl/human:test/decisions", json=payload,
                         headers={**HEADERS, "Idempotency-Key": "human:spoof"})
    assert result.status_code == 502 and not state.worker_documents and not state.idempotency


def test_hitl_future_projection_cannot_grant_a_decision(configured, monkeypatch):
    state, client = configured
    review = seed_review(state)
    state.reviews[review.review_ref] = review.model_copy(update={"created_at":utc_now()+timedelta(minutes=1)})
    monkeypatch.setenv("AIGP_CONSOLE_HITL_RESOLVER", "fixture:resolver")
    monkeypatch.setattr(operations, "load_extension", lambda _: pytest.fail("Future review reached its adopter resolver"))
    item = client.get(f"/v1/operations/hitl?application_ref={APP}", headers=HEADERS).json()[0]
    assert not item["can_decide"]
    result = client.post("/v1/operations/hitl/human:test/decisions",
        json={"expected_digest":item["digest"],"decision":"approve","reason":"Reviewed"},
        headers={**HEADERS,"Idempotency-Key":"human:future"})
    assert result.status_code == 409 and not state.worker_documents


def test_build_assistant_binds_selected_system_and_reports_edit_fences(configured):
    state, client = configured
    system = state.systems["system:reference"]
    second = system.model_copy(update={"system_ref": "system:second"})
    assert second.system_ref != system.system_ref
    state.systems[second.system_ref] = second
    request = {"section": "build", "application_ref": APP, "message": "Configure this system"}
    assert client.post("/v1/assistant/proposals", json=request, headers=HEADERS).status_code == 422
    assert client.post("/v1/assistant/proposals", json={**request, "system_ref": "system:foreign"}, headers=HEADERS).status_code == 404
    setup = operations.save_build_setup(state, system, BuildSetupUpdate.model_validate(setup_payload()), "actor:builder").setup
    proposal = client.post("/v1/assistant/proposals", json={**request, "system_ref": system.system_ref}, headers=HEADERS).json()
    assert proposal["system_ref"] == system.system_ref and proposal["system_digest"] == system.digest
    assert proposal["build_setup_digest"] == setup.digest
    assert proposal["governance_digest"] == operations.build_projection(state, system).inherited_controls.digest


@pytest.mark.parametrize("patch", [{"use_case": ""}, {"owner_ref": {}}, {"required_gate_refs": ["ci:reference@1", "ci:reference@1"]},
                                 {"budget_profile_ref": None}])
def test_build_assistant_rejects_invalid_editor_values_and_budget_weakening(configured, patch):
    state, _ = configured
    context = assistant.assistant_context(state, AssistantRequest(section="build", application_ref=APP, message="configure"))
    context["inherited_controls"]["finops_profile_ref"] = "budget:enterprise@1"
    context["choices"]["budget_profile_refs"] = ["budget:enterprise@1"]
    with pytest.raises(ValueError):
        assistant.safe_patch(assistant.AssistantResponse(summary="Proposal", recommendations=(), proposed_configuration=patch), context)


def test_operational_observations_require_aware_timestamps_and_do_not_show_future_data(configured):
    from pydantic import ValidationError

    from aigp_console_api.operations_contracts import CostObservation
    state, client = configured
    stamp = utc_now()
    cost = dict(amount=12, currency="USD", window_start=stamp-timedelta(days=1), window_end=stamp,
                source="billing:fixture", observed_at=stamp, expires_at=stamp+timedelta(minutes=10))
    with pytest.raises(ValidationError):
        CostObservation.model_validate({**cost, "expires_at": stamp.replace(tzinfo=None)})
    resource = ResourceInstance(resource_ref="resource:future", capability="gateway", group_id="control_plane",
        label="Future gateway", application_ref=APP, instance_kind="registered-resource", status="healthy",
        status_source="adopter-inventory", observed_at=stamp+timedelta(minutes=5),
        cost=CostObservation.model_validate({**cost, "observed_at":stamp+timedelta(minutes=5)}))
    state.configured_resources[resource.resource_ref] = resource
    projection = client.get(f"/v1/operations/dashboard?application_ref={APP}", headers=HEADERS).json()
    item = next(row for group in projection["groups"] for row in group["instances"] if row["resource_ref"] == resource.resource_ref)
    assert item["status"] == "unknown" and item["status_source"] == "future-adopter-observation"
    assert item["cost"] is None and projection["cost_status"] == "unavailable"


@pytest.mark.parametrize("observed_at,expires_at", [(None, None), ("old", None), (None, "future")])
def test_live_resource_status_without_both_freshness_fences_is_unknown(configured, observed_at, expires_at):
    state, client = configured
    stamp = utc_now()
    resource = ResourceInstance(resource_ref="resource:no-fence", capability="gateway", group_id="control_plane",
        label="No freshness fence", application_ref=APP, instance_kind="registered-resource", status="running",
        status_source="adopter-inventory", observed_at=stamp-timedelta(days=1) if observed_at else None,
        expires_at=stamp+timedelta(minutes=5) if expires_at else None)
    state.configured_resources[resource.resource_ref] = resource
    result = client.get("/v1/operations/resources/"+resource.resource_ref, headers=HEADERS).json()
    assert result["instance"]["status"] == "unknown"
    assert result["instance"]["status_source"] == "adopter-observation-missing-freshness"


def test_future_health_is_not_a_live_healthy_dashboard_signal(configured):
    state, client = configured
    stamp = utc_now()
    state.health["component:future"] = HealthProjection(component_ref="component:future", scope_ref=ENV, status="healthy",
        facets={}, observed_at=stamp+timedelta(minutes=5), expires_at=stamp+timedelta(minutes=10))
    result = client.get(f"/v1/operations/dashboard?application_ref={APP}", headers=HEADERS).json()
    assert result["health"][0]["status"] == "unknown"
    assert result["health"][0]["reason_codes"] == ["observation-future"]


def test_control_helper_separates_enterprise_baseline_and_application_edits(configured):
    state, client = configured
    request = {"section": "control", "application_ref": APP, "message": "Change my baseline", "control_mode": "enterprise"}
    denied = client.post("/v1/assistant/proposals", json=request,
        headers={**HEADERS, "X-AIGP-Actions": "control:read,control:draft"})
    assert denied.status_code == 403
    response = client.post("/v1/assistant/proposals", json=request,
        headers={**HEADERS, "X-AIGP-Actions": "governance:read,governance:manage"}).json()
    assert response["control_mode"] == "enterprise" and response["can_apply"]
    assert response["required_action"] == "governance:manage"
    assert response["governance_digest"] == operations.build_projection(state, state.systems["system:reference"]).inherited_controls.digest
    patch = assistant.AssistantResponse(summary="Change identity", recommendations=(), proposed_configuration={"identity_profile_ref": "identity:new@1"})
    enterprise_context = assistant.assistant_context(state, AssistantRequest.model_validate(request))
    assert assistant.safe_patch(patch, enterprise_context) == patch.proposed_configuration
    application_context = assistant.assistant_context(state, AssistantRequest.model_validate({**request, "control_mode": "application"}))
    with pytest.raises(ValueError, match="inherited"):
        assistant.safe_patch(patch, application_context)


def test_operations_selects_authority_per_application_without_union_escalation(configured):
    state, client = configured
    foreign_app, foreign_env = "application:second", "environment:second"
    state.scopes[foreign_app] = ScopeRef(scope_type="application", safe_ref=foreign_app, display_name="Second",
        security_domain_ref="security-domain:local", environment=foreign_env)
    state.scopes[foreign_env] = ScopeRef(scope_type="environment", safe_ref=foreign_env, display_name="Second environment",
        security_domain_ref="security-domain:local", environment=foreign_env)
    state.configured_resources["resource:second"] = ResourceInstance(resource_ref="resource:second", capability="gateway",
        group_id="control_plane", label="Second gateway", application_ref=foreign_app, environment=foreign_env,
        instance_kind="registered-resource", status="configured", status_source="adopter-inventory")
    principal = ConsolePrincipal(identity=PrincipalIdentity(principal_type=PrincipalType.HUMAN, subject_key="actor:mixed",
        identity_provider="local", security_domain_id="security-domain:local"),
        actions=frozenset({"fleet:read", "execute:read"}), scope_refs=frozenset({APP, ENV, foreign_app, foreign_env}),
        action_scope_refs={"fleet:read": frozenset({APP, ENV}), "execute:read": frozenset({foreign_app, foreign_env})})
    client.app.dependency_overrides[resolve_principal] = lambda: principal
    result = client.get("/v1/operations/dashboard", params={"application_ref": foreign_app, "environment":foreign_env})
    assert result.status_code == 200 and "Second gateway" in result.text
    assert client.get("/v1/operations/resources/resource:second").status_code == 200
    assert client.get("/v1/operations/dashboard", params={"application_ref":foreign_app, "environment":ENV}).status_code == 403
    proposal = client.post("/v1/assistant/proposals", json={"section":"dashboard", "application_ref":foreign_app,
        "environment":foreign_env, "message":"Review this fleet"})
    assert proposal.status_code == 200


def test_retirement_uses_its_own_role_action_and_preserves_nomination_lineage(configured):
    from aigp_console_api.enterprise_contracts import CandidateNomination
    state, client = configured
    item = CandidateNomination(nomination_ref="nomination:retire", candidate_ref="candidate:retire", target_ref="target:reference",
        application_ref=APP, environment=ENV, nominated_by_ref="actor:builder", nominated_at=utc_now(), governance_digest="sha256:"+"a"*64)
    state.nominations[item.nomination_ref] = item
    body = {"expected_nominated_at":item.nominated_at.isoformat(), "expected_governance_digest":item.governance_digest,
            "reason":"Withdraw future promotion"}
    headers = {**HEADERS, "Idempotency-Key":"retire:role"}
    route = "/v1/execute/nominations/"+item.nomination_ref+"/retire"
    assert client.post(route, json=body, headers={**headers,"X-AIGP-Actions":"execute:promote"}).status_code == 403
    result = client.post(route, json=body, headers={**headers,"X-AIGP-Actions":"execute:retire"}).json()
    assert result["state"] == "retired" and result["nominated_by_ref"] == item.nominated_by_ref
    assert result["candidate_ref"] == item.candidate_ref and result["retired_by_ref"] == "actor:test"


@pytest.mark.parametrize("from_command", [False, True])
def test_original_delivery_setup_survives_editor_changes_in_fleet_and_resource_details(configured, from_command):
    from aigp_console_api.contracts import (
        BuildSetupSnapshot,
        DeploymentReviewProjection,
        IdempotencyRecord,
        ReleaseCandidate,
        WorkerDocument,
    )
    state, client = configured
    system = state.systems["system:reference"]
    setup = operations.save_build_setup(state, system, BuildSetupUpdate.model_validate(setup_payload()), "actor:builder").setup
    snapshot = BuildSetupSnapshot.model_validate(setup.model_dump(mode="json"))
    candidate = ReleaseCandidate(candidate_ref="candidate:snapshot", release_id="release:snapshot", system_ref=system.system_ref,
        system_digest=system.digest, control_profile_ref=system.control_profile_ref, control_profile_digest=system.control_profile_digest,
        source_revision="commit:test", signature_ref="signature:fixture", ci_profile_ref="ci:reference@1", state="certified",
        evidence_refs=(), created_at=utc_now(), build_setup_digest=setup.digest,
        build_setup_snapshot=None if from_command else snapshot)
    state.candidates[candidate.candidate_ref] = candidate
    state.candidate_systems[candidate.candidate_ref] = system
    state.deployment_reviews["review:snapshot"] = DeploymentReviewProjection(review_ref="review:snapshot",
        candidate_ref=candidate.candidate_ref, target_ref="target:reference", application_ref=APP, environment=ENV,
        requested_by_ref="actor:operator", job_ref="job:deployment", journey_ref="journey:deployment", state="verified",
        created_at=utc_now(), updated_at=utc_now())
    if from_command:
        state.idempotency["ci:snapshot"] = IdempotencyRecord(idempotency_key="ci:snapshot", operation="build.submit_ci",
            request_digest="sha256:"+"a"*64, result_ref="job:ci-snapshot", secondary_ref=candidate.candidate_ref, created_at=utc_now())
        state.worker_documents["command:job:ci-snapshot"] = WorkerDocument(document_ref="command:job:ci-snapshot",
            attributes={"operation":"aigp.console.ci.requested", "detail":{"system_ref":system.system_ref,
                "build_setup_digest":setup.digest, "build_setup":setup.model_dump(mode="json")}})
    operations.save_build_setup(state, system, BuildSetupUpdate.model_validate(setup_payload(
        expected_version=1, use_case="New editor use-case", owner_ref="team:changed")), "actor:builder")
    fleet = client.get("/v1/execute/fleet", headers=HEADERS).json()
    releases = client.get("/v1/releases/agents", headers=HEADERS).json()
    detail = client.get("/v1/operations/resources/review:snapshot", headers=HEADERS).json()["instance"]
    assert fleet[0]["delivery_setup_snapshot"] == releases[0]["delivery_setup_snapshot"] == snapshot.model_dump(mode="json")
    assert detail["delivery_setup_snapshot"] == snapshot.model_dump(mode="json")
    assert detail["use_case"] == setup.use_case and detail["owner_ref"] == setup.owner_ref


def test_reference_signed_artifact_binds_exact_immutable_delivery_setup(configured):
    """Local cryptographic/provider fixture; this does not issue native AWS calls."""
    import base64
    import hashlib
    import hmac
    import io
    import json
    from copy import deepcopy

    from agentic_harness_delivery.deployment.planning.review import review_digest
    from aigp_console_api import control_configuration, enterprise
    from aigp_console_api.control_configuration_contracts import ControlConfigurationUpdate
    from aigp_console_api.providers.aws.reference import ReferenceWorker, canonical

    state, _ = configured
    system = state.systems["system:reference"]
    setup = operations.save_build_setup(state, system, BuildSetupUpdate.model_validate(setup_payload()), "actor:builder").setup
    control_configuration.save_configuration(state, APP, "gateway", ControlConfigurationUpdate(
        expected_version=0, expected_governance_digest=enterprise.governance(state, APP).digest,
        configuration={"enabled": False, "target_requests_per_minute": 60}), "actor:admin")
    documents = {}
    class Provider:
        def sign(self, **kwargs):
            return {"Signature": hmac.digest(b"controlled-signing-fixture", kwargs["Message"], "sha256")}
        def verify(self, **kwargs):
            signature = hmac.digest(b"controlled-signing-fixture", kwargs["Message"], "sha256")
            return {"SignatureValid": hmac.compare_digest(signature, kwargs["Signature"])}
        def put_object(self, **kwargs):
            assert kwargs["IfNoneMatch"] == "*"
            documents[kwargs["Key"]] = json.loads(kwargs["Body"])
            return {"VersionId": "fixture-version"}
        def get_object(self, **kwargs):
            assert kwargs["VersionId"] == "fixture-version"
            return {"Body": io.BytesIO(canonical(documents[kwargs["Key"]]))}
    provider = Provider()
    adapter = object.__new__(ReferenceWorker)
    adapter.stack_name, adapter.bucket, adapter.release_key = "fixture-reference", "fixture-bucket", "issuer:fixture"
    adapter.client = lambda _: provider
    dispatcher = Dispatcher()
    job, _ = BuildService(state, dispatcher=dispatcher).submit_ci(system.system_ref,
        requested_by_ref="actor:builder", source_revision="commit:test", idempotency_key="ci:signed-snapshot")
    ConsoleWorker(state, adapter).handle(*dispatcher.commands[0])
    candidate = next(iter(state.candidates.values()))
    assert candidate.build_setup_snapshot.model_dump(mode="json") == setup.model_dump(mode="json")
    assert adapter.artifact(candidate)["build_setup"] == setup.model_dump(mode="json")
    assert adapter.artifact(candidate)["owner_configurations"] == candidate.owner_configuration_snapshot
    assert candidate.owner_configuration_digest == enterprise.governance(state, APP).configuration_digest
    owner_evidence = next(state.evidence[ref] for ref in candidate.evidence_refs
        if state.evidence[ref].attributes.get("owner_configuration_digest"))
    assert owner_evidence.attributes["provider_applied"] is False
    assert owner_evidence.attributes["configuration_effect"] == "reviewed-intent-schema"
    immutable_owner = deepcopy(candidate.owner_configuration_snapshot)
    dispatcher.commands[0][1]["owner_configurations"]["gateway"]["configuration"]["target_requests_per_minute"] = 999
    assert candidate.owner_configuration_snapshot == immutable_owner
    spoofed_owner = deepcopy(candidate.owner_configuration_snapshot)
    spoofed_owner["gateway"]["configuration"]["target_requests_per_minute"] = 100
    with pytest.raises(ValueError, match="snapshot"):
        adapter.artifact(candidate.model_copy(update={"owner_configuration_snapshot": spoofed_owner}))
    spoofed = candidate.model_copy(update={"build_setup_snapshot":candidate.build_setup_snapshot.model_copy(update={"owner_ref":"team:spoofed"})})
    with pytest.raises(ValueError, match="snapshot"):
        adapter.artifact(spoofed)
    # Even an envelope with a valid fixture signature and outer artifact digest
    # cannot substitute setup values while retaining the certified setup digest.
    document = documents[f"candidates/{candidate.candidate_ref}.json"]
    payload = document["payload"]
    payload["artifact"]["build_setup"]["owner_ref"] = "team:spoofed"
    digest = review_digest(payload["artifact"])
    payload["artifact_digest"] = digest
    payload["owner_candidate"]["artifacts"][0]["digest"] = digest
    message = hashlib.sha256(canonical(payload)).digest()
    document["signature"] = base64.b64encode(provider.sign(Message=message)["Signature"]).decode()
    with pytest.raises(ValueError, match="snapshot"):
        adapter.artifact(candidate.model_copy(update={"artifact_digest":digest}))


@pytest.mark.parametrize("defect", ["foreign-resource","foreign-row","oversize","future-log","unredacted-log",None])
def test_telemetry_port_fences_each_record_and_redacts_credentials(configured, monkeypatch, defect):
    state, client = configured
    dashboard = client.get(f"/v1/operations/dashboard?application_ref={APP}",headers=HEADERS).json()
    ref = next(row["resource_ref"] for group in dashboard["groups"] for row in group["instances"])
    monkeypatch.setenv("AIGP_CONSOLE_TELEMETRY_FACTORY","fixture:telemetry")
    captured = []
    class Provider:
        def query(self,**kwargs):
            captured.append(kwargs)
            span = {"trace_ref":"trace:test","span_ref":"span:test","resource_ref":ref,"application_ref":APP,"environment":None,
                "operation":"test invocation", "started_at":utc_now().isoformat(),"status":"ok","source":"provider:fixture"}
            log = {"log_ref":"log:test","resource_ref":ref,"application_ref":APP,"environment":None,
                "observed_at":utc_now().isoformat(),"severity":"info","message":"authorization=token secret=test Bearer example.token.value",
                "source":"provider:fixture","redacted":True}
            if defect == "future-log":
                log["observed_at"] = (utc_now()+timedelta(minutes=1)).isoformat()
            if defect == "unredacted-log":
                log["redacted"] = False
            return {"resource_ref":"resource:foreign" if defect == "foreign-resource" else ref,"application_ref":APP,"environment":None,
                "source":"provider:fixture","observed_at":utc_now().isoformat(), "reason":"Fixture adapter evidence", "trace_status":"available",
                "log_status":"available", "spans":[{**span,"application_ref":"application:foreign"}] if defect=="foreign-row" else [span],
                "logs":[log]*101 if defect=="oversize" else [log]}
    monkeypatch.setattr(operations,"load_extension",lambda _:Provider())
    result = client.get("/v1/operations/resources/"+ref,headers=HEADERS).json()
    assert captured[0] == {"resource_ref":ref,"application_ref":APP,"environment":None,"limit":100}
    if defect:
        assert result["spans"] == result["logs"] == [] and result["trace_status"] == "unavailable"
        assert "invalid scope" in result["telemetry_reason"]
    else:
        assert result["trace_status"] == result["log_status"] == "available"
        assert len(result["spans"]) == len(result["logs"]) == 1
        assert "secret=test" not in result["logs"][0]["message"] and "example.token.value" not in result["logs"][0]["message"]
    # Fleet visibility alone cannot query native logs or traces.
    before = len(captured)
    response = client.get("/v1/operations/resources/"+ref,headers={**HEADERS,"X-AIGP-Actions":"fleet:read"}).json()
    assert response["spans"] == response["logs"] == [] and len(captured)==before


def test_mandatory_evaluations_come_from_control_not_the_builders_system(configured):
    state, _ = configured
    system = next(item for item in state.systems.values() if item.system_ref == "system:reference")
    assert operations.build_projection(state, system).mandatory_evaluation_profile_refs == ("evaluation:reference@1",)
    # A Builder who widens its own system's set does not widen Control's mandatory set.
    widened = system.model_copy(update={"evaluation_profile_refs": ("evaluation:reference@1", "evaluation:builder@1")})
    assert operations.build_projection(state, widened).mandatory_evaluation_profile_refs == ("evaluation:reference@1",)
    # Control off (empty set, the demo default) leaves nothing mandatory.
    baseline = operations.enterprise.governance(state, APP)
    state.governance[APP] = baseline.model_copy(update={"controls": baseline.controls.model_copy(
        update={"evaluation_profile_refs": ()})})
    assert operations.build_projection(state, system).mandatory_evaluation_profile_refs == ()
