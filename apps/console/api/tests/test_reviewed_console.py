"""Reviewed Console flow: candidates, deployment reviews, approvals and Cognito pre-token claims."""

from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from agentic_harness_delivery.deployment import (
    ChangeApprovalEvidence,
    DeploymentReviewReceipt,
    DeploymentTarget,
    ReadinessRequirement,
)
from aigp_console_api.adoption import apply_adoption_bundle
from aigp_console_api.contracts import (
    JobState,
    ReleaseCandidate,
    utc_now,
)
from aigp_console_api.main import create_app
from aigp_console_api.providers.aws.cognito import (
    CONSOLE_TENANT_ID,
    pre_token_attributes,
    require_pre_token_attributes,
)
from aigp_console_api.providers.aws.cognito import handler as claims_handler
from aigp_console_api.providers.aws.reference import (
    ReferenceWorker,
    adoption_factory,
    evaluate_reference,
)
from aigp_console_api.services import BuildService
from aigp_console_api.state import ConsoleState
from aigp_console_api.work import ConsoleWorker, ReviewService


class Dispatcher:
    """Fake command dispatcher that records each dispatched command."""
    def __init__(self, state):
        self.state, self.commands = state, []

    def dispatch(self, *, operation, detail):
        """Check the job is stored before dispatch, record the command and return a request ref."""
        # A consumer can observe durable command state as soon as dispatch occurs.
        assert detail['job_ref'] in self.state.jobs
        self.commands.append((operation, detail))
        return 'request:provider'


class Issuer:
    """Fake approval issuer that checks the approval document."""
    def issue(self, document):
        """Check the approver and timestamp, then return a test issuer and proof."""
        assert document['actor_ref'] == 'actor:approver'
        assert document['approved_at'].endswith('Z')
        return 'issuer:test', 'test-proof'


def fixture_state():
    """Console state with the reference adoption bundle and one release candidate."""
    state = ConsoleState()
    apply_adoption_bundle(state, adoption_factory())
    system = state.systems['system:reference']
    candidate = ReleaseCandidate(candidate_ref='candidate:test', release_id='release:test', system_ref=system.system_ref,
        system_digest=system.digest, control_profile_ref=system.control_profile_ref, control_profile_digest=system.control_profile_digest,
        source_revision='sha:source', signature_ref='issuer:signed', ci_profile_ref='ci:reference@1', state='certified',
        evidence_refs=(), created_at=utc_now())
    state.candidates[candidate.candidate_ref] = candidate
    dispatcher = Dispatcher(state)
    return state, dispatcher, ReviewService(state, dispatcher, Issuer())


def ready_review(state, service):
    """Prepare a deployment review and mark it ready with a fixture receipt."""
    review = service.prepare('candidate:test', 'target:reference', 'actor:operator', 'prepare-1')
    receipt = fixture_receipt(review)
    review = review.model_copy(update={'state': 'ready', 'plan_digest': 'a' * 64,
                                     'expires_at': receipt.expires_at, 'receipt': receipt})
    state.deployment_reviews[review.review_ref] = review
    return review


def fixture_receipt(review):
    """A deployment review receipt bound to the review's environment."""
    stamp = utc_now()
    reference = {"ref": "fixture:proof", "digest": "a" * 64}
    target = {"provider": "fixture", "scope_ref": "fixture:provider",
              "environment": review.environment, "regions": ["fixture-region"],
              "principal_ref": "actor:worker"}
    return DeploymentReviewReceipt.model_validate({
        "receipt_id": review.review_ref, "intent_plan_digest": "b" * 64,
        "application_id": review.application_ref,
        "intent": {"release": reference, "target": target,
                   "verification": reference, "recovery": reference},
        "previews": [{"step_id": "step:fixture", "resource_id": "resource:fixture",
                      "target": target, "adapter_id": "adapter:fixture",
                      "inputs_digest": "c" * 64, "execution_ref": "operation:fixture",
                      "baseline": reference, "provider_evidence": reference,
                      "observed_at": stamp}],
        "created_at": stamp, "expires_at": stamp + timedelta(minutes=10),
    })


@pytest.mark.parametrize("mutation", [
    "missing-required", "failed", "stale-fixed", "future-report", "extra-report",
    "coverage-gap", "foreign-preview", "removal", "replacement", "foreign-application",
])
def test_approval_rejects_incomplete_or_mismatched_receipt_without_issuing_proof(mutation):
    state, _, service = fixture_state()
    review = ready_review(state, service)
    payload = review.receipt.model_dump(mode="json")
    report = {"check_id": "ready", "target": payload["intent"]["target"], "outcome": "passed",
              "observed_at": payload["created_at"], "evidence": payload["intent"]["verification"]}
    if mutation in {"missing-required", "failed", "stale-fixed", "future-report", "extra-report"}:
        payload["intent"]["requirements"] = [{"check_id": "ready", "max_age_seconds": 60}]
        payload["readiness"] = [report]
        if mutation == "missing-required":
            payload["readiness"] = []
        elif mutation == "failed":
            payload["readiness"][0]["outcome"] = "failed"
        elif mutation == "stale-fixed":
            payload["intent"]["requirements"][0]["recheck_before_each_step"] = False
            payload["created_at"] = (utc_now() - timedelta(minutes=2)).isoformat()
            payload["readiness"][0]["observed_at"] = payload["created_at"]
            payload["previews"][0]["observed_at"] = payload["created_at"]
        elif mutation == "future-report":
            payload["readiness"][0]["observed_at"] = (utc_now() + timedelta(seconds=1)).isoformat()
        else:
            payload["readiness"].append({**report, "check_id": "undeclared"})
    elif mutation == "coverage-gap":
        payload["previews"][0]["coverage_gaps"] = ["provider:unknown"]
    elif mutation == "foreign-preview":
        payload["previews"][0]["target"] = {**payload["intent"]["target"], "environment": "environment:foreign"}
    elif mutation == "foreign-application":
        payload["application_id"] = "application:foreign"
    else:
        payload["previews"][0]["effects"] = [{
            "resource_ref": "resource:fixture", "action": "remove" if mutation == "removal" else "modify",
            "replacement": mutation == "replacement",
        }]
    state.deployment_reviews[review.review_ref] = review.model_copy(
        update={"receipt": DeploymentReviewReceipt.model_validate(payload)})

    class NoIssuer:
        def issue(self, document):
            pytest.fail("Invalid receipt reached the approval issuer")

    service.issuer = NoIssuer()
    with pytest.raises(HTTPException) as denied:
        service.approve(review.review_ref, review.plan_digest, "actor:approver", "auth:decision", "gateway:verified")
    assert denied.value.status_code == 409
    assert not state.approvals
    assert state.deployment_reviews[review.review_ref].state == "ready"


def test_an_adopter_with_no_declared_readiness_checks_can_approve_a_complete_receipt():
    state, _, service = fixture_state()
    review = ready_review(state, service)
    assert review.receipt.intent.requirements == review.receipt.readiness == ()
    assert service.approve(review.review_ref, review.plan_digest, "actor:approver",
                           "auth:decision", "gateway:verified").state == "approved"


def test_prepare_is_durable_and_idempotent():
    state, dispatcher, service = fixture_state()
    first = service.prepare('candidate:test', 'target:reference', 'actor:operator', 'prepare-1')
    second = service.prepare('candidate:test', 'target:reference', 'actor:operator', 'prepare-1')
    assert first == second
    assert len(dispatcher.commands) == 1
    assert state.jobs[first.job_ref].state is JobState.QUEUED
    with pytest.raises(HTTPException, match='another request'):
        service.prepare('candidate:test', 'target:reference', 'actor:other', 'prepare-1')


def test_ci_dispatch_failure_keeps_one_durable_command_and_retries_delivery():
    state, _, _ = fixture_state()
    class RecoveringDispatcher:
        calls = 0
        def dispatch(self, *, operation, detail):
            self.calls += 1
            job = state.jobs[detail["job_ref"]]
            assert state.job_events[job.job_ref]
            assert state.idempotency["ci-retry"].result_ref == job.job_ref
            if self.calls == 1:
                raise RuntimeError("Provider acknowledgement unavailable")
            return "request:confirmed"
    dispatcher = RecoveringDispatcher()
    service = BuildService(state, dispatcher=dispatcher)
    from aigp_console_api.operations import save_build_setup
    from aigp_console_api.operations_contracts import BuildSetupUpdate
    save_build_setup(state, state.systems["system:reference"], BuildSetupUpdate.model_validate({
        "expected_version":0,"use_case":"Fixture digest","owner_ref":"owner:fixture","runtime_ref":"runtime:python@1",
        "sdk_ref":"sdk:aigp-python@0.2.1","orchestration_ref":"orchestration:reference-digest@1","identity_ref":"identity:worker@1",
        "required_gate_refs":["ci:reference@1"],"evaluation_profile_refs":["evaluation:reference@1"]}), "actor:operator")
    kwargs = dict(requested_by_ref="actor:operator", source_revision="commit:fixed", idempotency_key="ci-retry")
    with pytest.raises(HTTPException) as raised:
        service.submit_ci("system:reference", **kwargs)
    assert raised.value.status_code == 503
    first_job = next(iter(state.jobs.values()))
    job, candidate = service.submit_ci("system:reference", **kwargs)
    assert len(state.jobs) == 1
    assert job.job_ref == first_job.job_ref and job.provider_request_ref == "request:confirmed"
    assert candidate is None
    assert dispatcher.calls == 2


def test_preparation_is_not_approval_or_execution():
    state, dispatcher, service = fixture_state()
    review = ready_review(state, service)
    with pytest.raises(HTTPException) as raised:
        service.execute(review.review_ref, review.plan_digest, 'actor:operator', 'execute-1')
    assert raised.value.status_code == 409
    assert len(dispatcher.commands) == 1
    approved = service.approve(review.review_ref, review.plan_digest, 'actor:approver', 'auth:decision', 'gateway:verified')
    assert approved.state == 'approved'
    result = service.execute(review.review_ref, review.plan_digest, 'actor:operator', 'execute-1')
    assert result.state == 'executing'
    replay = service.execute(review.review_ref, review.plan_digest, 'actor:operator', 'execute-1')
    assert replay == result
    assert len(dispatcher.commands) == 2


@pytest.mark.parametrize('mutation', ['expired', 'wrong-digest', 'unsigned'])
def test_invalid_review_or_candidate_cannot_reach_execution(mutation):
    state, dispatcher, service = fixture_state()
    if mutation == 'unsigned':
        candidate = state.candidates['candidate:test']
        state.candidates[candidate.candidate_ref] = candidate.model_copy(update={'signature_ref': 'signature:local-development:unsigned'})
        with pytest.raises(HTTPException):
            service.prepare(candidate.candidate_ref, 'target:reference', 'actor:operator', 'prepare-1')
        assert dispatcher.commands == []
        return
    review = ready_review(state, service)
    if mutation == 'expired':
        state.deployment_reviews[review.review_ref] = review.model_copy(update={'expires_at': utc_now() - timedelta(seconds=1)})
    with pytest.raises(HTTPException):
        service.approve(review.review_ref, 'b' * 64 if mutation == 'wrong-digest' else review.plan_digest,
                        'actor:approver', 'auth:decision', 'gateway:verified')
    assert len(dispatcher.commands) == 1
    assert not state.approvals


def test_worker_completes_once_and_does_not_replay_an_unknown_running_job():
    state, dispatcher, service = fixture_state()
    review = service.prepare('candidate:test', 'target:reference', 'actor:operator', 'prepare-1')
    class Adapter:
        calls = 0
        def prepare(self, state, current):
            self.calls += 1
            receipt = fixture_receipt(current)
            return current.model_copy(update={'state': 'ready', 'plan_digest': 'a' * 64,
                                              'receipt': receipt, 'expires_at': receipt.expires_at})
    adapter = Adapter()
    worker = ConsoleWorker(state, adapter)
    command = dispatcher.commands[0]
    worker.handle(*command)
    worker.handle(*command)
    assert adapter.calls == 1
    assert state.jobs[review.job_ref].state is JobState.SUCCEEDED
    state.jobs[review.job_ref] = state.jobs[review.job_ref].model_copy(update={'state': JobState.RUNNING})
    with pytest.raises(RuntimeError, match='reconciliation'):
        worker.handle(*command)
    assert adapter.calls == 1


@pytest.mark.parametrize("mutation", ["approval-expired", "approval-review", "approval-plan", "review-expired"])
def test_queued_execution_rechecks_approval_before_calling_any_adopter(mutation):
    state, dispatcher, service = fixture_state()
    review = ready_review(state, service)
    service.approve(review.review_ref, review.plan_digest, "actor:approver", "auth:decision", "gateway:verified")
    queued = service.execute(review.review_ref, review.plan_digest, "actor:operator", "execute-delay")
    approval = state.approvals[review.review_ref]
    if mutation == "review-expired":
        state.deployment_reviews[review.review_ref] = queued.model_copy(
            update={"expires_at": utc_now() - timedelta(seconds=1)})
    else:
        updates = {
            "approval-expired": {"expires_at": utc_now() - timedelta(seconds=1)},
            "approval-review": {"review_ref": "review:another"},
            "approval-plan": {"plan_digest": "f" * 64},
        }
        state.approvals[review.review_ref] = approval.model_copy(update=updates[mutation])

    class Adapter:
        calls = 0

        def execute(self, state, review, approval):
            self.calls += 1
            return review.model_copy(update={"state": "verified"})

    adapter = Adapter()
    with pytest.raises(ValueError, match="approval|review"):
        ConsoleWorker(state, adapter).handle(*dispatcher.commands[-1])
    assert adapter.calls == 0
    assert state.jobs[queued.job_ref].state is JobState.FAILED
    assert state.deployment_reviews[review.review_ref].state == "failed"
    assert state.evidence[state.jobs[queued.job_ref].evidence_refs[-1]].outcome == "failed"


@pytest.mark.parametrize("field", ["plan_digest", "receipt", "expires_at", "governance_digest"])
def test_worker_execution_cannot_replace_the_approved_receipt_or_plan(field):
    state, dispatcher, service = fixture_state()
    review = ready_review(state, service)
    service.approve(review.review_ref, review.plan_digest, "actor:approver", "auth:decision", "gateway:verified")
    queued = service.execute(review.review_ref, review.plan_digest, "actor:operator", "execute-result")

    class Adapter:
        def execute(self, state, current, approval):
            replacements = {
                "plan_digest": "f" * 64,
                "receipt": current.receipt.model_copy(update={"receipt_id": "receipt:other"}),
                "expires_at": current.expires_at + timedelta(minutes=1),
                "governance_digest": "sha256:" + "f" * 64,
            }
            return current.model_copy(update={"state": "verified", field: replacements[field]})

    with pytest.raises(ValueError, match="approved plan or receipt"):
        ConsoleWorker(state, Adapter()).handle(*dispatcher.commands[-1])
    assert state.jobs[queued.job_ref].state is JobState.FAILED
    assert state.deployment_reviews[review.review_ref].state == "failed"
    assert state.deployment_reviews[review.review_ref].plan_digest == review.plan_digest
    assert state.deployment_reviews[review.review_ref].receipt == review.receipt


def test_worker_cannot_report_ready_without_a_complete_receipt():
    state, dispatcher, service = fixture_state()
    review = service.prepare("candidate:test", "target:reference", "actor:operator", "prepare-incomplete")

    class Adapter:
        def prepare(self, state, current):
            return current.model_copy(update={"state": "ready", "plan_digest": "a" * 64})

    with pytest.raises(HTTPException) as invalid:
        ConsoleWorker(state, Adapter()).handle(*dispatcher.commands[-1])
    assert invalid.value.status_code == 409
    assert state.jobs[review.job_ref].state is JobState.FAILED
    assert state.deployment_reviews[review.review_ref].state == "failed"


def test_seeding_does_not_reset_activated_controls_or_saved_systems():
    state, _, _ = fixture_state()
    activation = state.activations['application:reference'].model_copy(update={'profile_ref': 'control:changed@2'})
    state.activations['application:reference'] = activation
    system = state.systems['system:reference'].model_copy(update={'version': 9})
    state.systems[system.system_ref] = system
    apply_adoption_bundle(state, adoption_factory())
    assert state.activations['application:reference'] == activation
    assert state.systems[system.system_ref] == system


def test_cross_scope_cannot_read_job_evidence_or_approve_review():
    state, _, service = fixture_state()
    review = ready_review(state, service)
    client = TestClient(create_app(state))
    headers = {'X-AIGP-Subject': 'other', 'X-AIGP-Actions': '*', 'X-AIGP-Scopes': 'application:other'}
    assert client.get(f'/v1/jobs/{review.job_ref}', headers=headers).status_code == 403
    assert client.get(f'/v1/jobs/{review.job_ref}/events', headers=headers).status_code == 403
    assert client.get(f'/v1/execute/evidence?journey_ref={review.journey_ref}', headers=headers).status_code == 403
    assert client.post(f'/v1/execute/deployment-reviews/{review.review_ref}/approval', headers=headers,
                       json={'expected_plan_digest': review.plan_digest}).status_code == 403


def test_reference_evaluation_executes_required_cases():
    result = evaluate_reference()
    assert result.passed
    assert result.summary.total_evaluations == 2
    assert result.runs[0].dataset.case_ids == ('empty', 'abc')


def test_changed_active_controls_fail_volatile_execution_readiness():
    state, _, _ = fixture_state()
    worker = object.__new__(ReferenceWorker)
    target = DeploymentTarget(provider="aws-cloudformation", scope_ref="aws-account:123456789012",
        principal_ref="arn:aws:sts::123456789012:assumed-role/Worker/session", environment="environment:reference", regions=("us-west-2",))
    worker.target = lambda: target
    requirement = ReadinessRequirement(check_id="reference:active-control-binding", max_age_seconds=120)
    candidate = state.candidates["candidate:test"]
    assert worker.readiness(requirement, target, now=utc_now(), state=state, candidate=candidate).outcome == "passed"
    state.activations["application:reference"] = state.activations["application:reference"].model_copy(update={"digest": "sha256:" + "f" * 64})
    assert worker.readiness(requirement, target, now=utc_now(), state=state, candidate=candidate).outcome == "failed"


def test_cognito_adds_access_claims_from_admin_attributes_only(monkeypatch):
    monkeypatch.setenv('AIGP_CONSOLE_TENANT_ID', 'tenant:test')
    event = {'version': '2', 'request': {'userAttributes': {'custom:provider_tenant_id': 'tenant:test',
                                                          'custom:scope_refs': '["application:test"]'}}}
    claims = claims_handler(event, None)['response']['claimsAndScopeOverrideDetails']['accessTokenGeneration']['claimsToAddOrOverride']
    assert claims == {'tenant_id': 'tenant:test', 'aigp:scope_refs': ['application:test']}
    with pytest.raises(ValueError):
        claims_handler({'version': '2', 'request': {'userAttributes': {}}}, None)


def test_created_users_carry_the_attributes_the_trigger_requires(monkeypatch):
    """One contract: what creators set is what the trigger accepts; anything less is refused first."""
    monkeypatch.setenv('AIGP_CONSOLE_TENANT_ID', CONSOLE_TENANT_ID)
    for scopes in ((), ('application:test',)):
        attributes = pre_token_attributes(scopes)
        require_pre_token_attributes(attributes)
        event = {'version': '2', 'request': {'userAttributes': {row['Name']: row['Value'] for row in attributes}}}
        claims_handler(event, None)
    for attributes in ([], [{'Name': 'custom:provider_tenant_id', 'Value': CONSOLE_TENANT_ID}],
                       [{'Name': 'custom:scope_refs', 'Value': '[]'}],
                       pre_token_attributes(tenant='other'),
                       [{'Name': 'custom:provider_tenant_id', 'Value': CONSOLE_TENANT_ID},
                        {'Name': 'custom:scope_refs', 'Value': '{"a": 1}'}]):
        with pytest.raises(ValueError, match='refused'):
            require_pre_token_attributes(attributes)
    template = (Path(__file__).resolve().parents[4] / 'apps/console/infra/templates/console.yaml').read_text()
    assert f'  TenantId:\n    Type: String\n    Default: "{CONSOLE_TENANT_ID}"' in template


def test_demo_approval_names_the_console_api_role_as_its_recorder(monkeypatch):
    from aigp_console_api import demo_mode
    from aigp_console_api.contracts import ConsoleApproval

    account = "123456789012"
    monkeypatch.setenv("AIGP_HARDENING_MODE", "demo")
    monkeypatch.setenv("AIGP_CONSOLE_APPROVAL_ISSUER_ROLE", f"arn:aws:iam::{account}:role/ConsoleApiRole")
    stamp = utc_now()
    document = dict(approval_ref="approval:1", review_ref="review:1", plan_digest="a" * 64, actor_ref="actor:approver",
                    authorization_decision_ref="decision:1", authentication_request_ref="request:1",
                    approved_at=stamp.isoformat(), expires_at=(stamp + timedelta(minutes=10)).isoformat())
    payload = ConsoleApproval(**document, issuer_ref="pending", proof="pending").model_dump(mode="json", exclude={"issuer_ref", "proof"})
    issuer, proof = demo_mode.approval_issuer_factory().issue(payload)
    approval = ConsoleApproval(**payload, issuer_ref=issuer, proof=proof)
    worker = object.__new__(ReferenceWorker)
    worker.account = account
    principal, request_id = worker.approval_principal(approval, payload)
    # The SDK's evidence validator accepts it: an IAM ARN in the approval account.
    ChangeApprovalEvidence(approval_id="approval:1", change_ref="review:1", approved_by_principal_arn=principal,
        executor_principal_arn=f"arn:aws:sts::{account}:assumed-role/Worker/session", plan_digest="a" * 64,
        account_id=account, environment="environment:reference", application_id="application:reference",
        resource_ids=("reference-stack",), approved_at=approval.approved_at, expires_at=approval.expires_at,
        cloudtrail_request_id=request_id, approver_authentication_request_id=request_id)
    with pytest.raises(ValueError):
        worker.approval_principal(approval, {**payload, "plan_digest": "b" * 64})
