"""T10.12: add a model to a use case through one Control route, with a receipt and no deployment. Hermetic: the
task Lambdas' real steps against shaped fake Bedrock and AgentCore clients, a fake policy service, in-memory state."""
from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from agentic_harness.core.clock import SystemClock
from agentic_harness.core.gateway_policies import PolicyLanguage
from apps.console.api.tests.aws_shapes import shaped
from apps.console.api.tests.test_hookup_flow import FakeTable
from aigp_console_api.model_route_routes import AddModel, ModelRouteService, RemoveModel
from aigp_console_api.onboarding import hookup_flow, hookup_lambda, provisioning_lambda
from aigp_console_api.policy_routes import PolicyText
from aigp_console_api.state import ConsoleState
from aigp_console_api.use_case_registry import (
    Kit,
    RecordReader,
    UseCase,
    UseCaseGrants,
    UseCaseRecord,
)

SYSTEM = "arn:aws:bedrock:us-west-2:000000000000:inference-profile/us.anthropic.claude-haiku-4-5-v1:0"
PROFILE = "arn:aws:bedrock:us-west-2:000000000000:application-inference-profile/abc123def456"
GATEWAY = "aigp-np-gateway-abcdefghij"
SCOPE = "application-environment:uc2-np"
PERMIT = PolicyText(name="permit_uc2_model", language=PolicyLanguage("cedar"),
                    statement='permit(principal, action, resource) when { context.model == "uc2" };')


@shaped("bedrock")
class FakeBedrock:
    """Fake Bedrock client for application inference profiles."""
    def __init__(self):
        self.created, self.deleted = [], []

    def create_inference_profile(self, **request):
        """Record the request and return an active profile."""
        self.created.append(request)
        return {"inferenceProfileArn": PROFILE, "status": "ACTIVE"}

    def delete_inference_profile(self, **request):
        """Record the deleted profile."""
        self.deleted.append(request["inferenceProfileIdentifier"])
        return {"inferenceProfileArn": request["inferenceProfileIdentifier"], "status": "ACTIVE"}


@shaped("bedrock-agentcore-control")
class FakeGateway:
    """Fake AgentCore Gateway client for model targets; can fail creates."""
    def __init__(self, fail=False):
        self.created, self.deleted, self.fail = [], [], fail

    def create_gateway_target(self, **request):
        """Record the target, or raise the configured validation error."""
        if self.fail:
            raise RuntimeError("ValidationException: the Gateway role cannot invoke the profile")
        self.created.append(request)
        return {"gatewayArn": f"arn:aws:bedrock-agentcore:us-west-2:000000000000:gateway/{GATEWAY}",
                "targetId": "TGT0000001", "name": request["name"], "status": "CREATING"}

    def delete_gateway_target(self, **request):
        """Record the deleted target ID."""
        self.deleted.append(request["targetId"])
        return {"gatewayArn": GATEWAY, "targetId": request["targetId"], "status": "DELETING"}


class FakePolicies:
    """Fake gateway policy service that records publishes and removals."""
    def __init__(self):
        self.published, self.removed = [], []

    def view(self, scope_ref):
        """Return a view with no policies."""
        return SimpleNamespace(policies=())

    def publish(self, request, actor):
        """Record the publish request."""
        self.published.append(request)
        return SimpleNamespace(operation_ref="job:publish-1")

    def remove(self, request, actor):
        """Record the remove request."""
        self.removed.append(request)
        return SimpleNamespace(operation_ref="job:remove-1")


def _record():
    use_case = UseCase(id="uc2", use_case_ref="use-case:uc2", application_ref="application:uc2", display_name="Scratch",
                       try_agent_target="kit:dev/Agent.Arn", generator="bundle-v1",
                       kit=Kit(repository="https://example.com/kit.git", commit="a" * 40, path="kit"))
    return UseCaseRecord(use_case=use_case, environments=("np",), grants=UseCaseGrants(), version=1, status="approved",
                         reason="scratch", prepared_by="a", prepared_at=datetime(2026, 11, 19, tzinfo=UTC))


@pytest.fixture
def wired():
    state = ConsoleState()
    state.use_cases["uc2"] = _record()
    bedrock, gateway, policies = FakeBedrock(), FakeGateway(), FakePolicies()
    provisioning_deps = provisioning_lambda.Deps(records=state.use_cases, plans={}, reader=None, template_pin={},
                                                 platform={}, environment="np", bedrock=bedrock)
    approvals = hookup_flow.ApprovalTable(FakeTable())
    provisioning_deps.approvals = approvals
    hookup_deps = SimpleNamespace(gateway=gateway, gateway_id=GATEWAY, region="us-west-2", approvals=approvals,
                                  use_cases=RecordReader(state, refresh_seconds=0), clock=SystemClock())
    service = ModelRouteService(
        state, policies=policies, approvals=approvals,
        provisioning=lambda step, payload: provisioning_lambda.dispatch({"step": step, **payload}, provisioning_deps),
        hookup=lambda step, payload: hookup_lambda.dispatch({"step": step, **payload}, hookup_deps))
    return SimpleNamespace(state=state, service=service, bedrock=bedrock, gateway=gateway, policies=policies,
                           hookup_deps=hookup_deps, provisioning_deps=provisioning_deps)


def _add(wired, **overrides):
    request = AddModel(system_profile_arn=SYSTEM, scope_ref=SCOPE, expected_head_version=3, permits=(PERMIT,),
                       reason="second model for uc2", **overrides)
    return wired.service.add("uc2", request, "user:controller")


def test_step1_the_profile_is_copied_from_the_system_profile_and_tagged_model_route_on_create(wired):
    receipt = _add(wired).attributes
    (call,) = wired.bedrock.created
    assert call["modelSource"] == {"copyFrom": SYSTEM}
    assert {"key": "aigp:component", "value": "model-route"} in call["tags"]  # the T8.11 Gateway statement's tag
    assert receipt["profile_arn"] == PROFILE and receipt["tags"]["aigp:use-case"] == "uc2"


def test_step2_the_gateway_inference_target_names_the_profile_with_gateway_iam_role(wired):
    receipt = _add(wired).attributes
    (call,) = wired.gateway.created
    assert call["credentialProviderConfigurations"] == [{"credentialProviderType": "GATEWAY_IAM_ROLE"}]
    operation = call["targetConfiguration"]["inference"]["provider"]["operations"][0]
    assert operation == {"path": "/model/{model}/invoke", "models": [{"model": PROFILE}]}  # by ARN, as the kit's
    assert receipt["target_id"] == "TGT0000001" and receipt["target_name"] == call["name"]


def test_step3_the_permits_go_through_the_policy_publish_with_the_reason(wired):
    receipt = _add(wired).attributes
    (published,) = wired.policies.published
    assert published.scope_ref == SCOPE and published.expected_head_version == 3
    assert published.policies == (PERMIT,) and published.reason == "second model for uc2"
    assert receipt["permits"] == ["permit_uc2_model"] and receipt["policy_operation_ref"] == "job:publish-1"


def test_step4_a_new_record_version_carries_the_model_for_the_controller_to_approve(wired):
    receipt = _add(wired).attributes
    pending = wired.state.use_case_versions["uc2@000002"]
    assert pending.status == "pending" and pending.use_case.model_routes == (PROFILE,)
    assert receipt["client_version"] == 2 and receipt["approver"] == "user:controller"
    assert wired.state.use_cases["uc2"].version == 1  # nothing deployed, the approved head unchanged


def test_removal_reverses_the_receipt_target_before_profile(wired):
    added = _add(wired)
    wired.state.use_cases["uc2"] = wired.state.use_case_versions["uc2@000002"].model_copy(update={"status": "approved"})
    removed = wired.service.remove("uc2", RemoveModel(receipt_ref=added.receipt_ref, reason="drop it"), "user:controller")
    assert wired.gateway.deleted == ["TGT0000001"] and wired.bedrock.deleted == [PROFILE]
    assert wired.policies.removed[0].names == ("permit_uc2_model",)
    assert wired.state.use_case_versions["uc2@000003"].use_case.model_routes == ()
    assert wired.state.evidence[removed.receipt_ref].outcome == "passed"


def test_a_failed_step_still_writes_the_receipt_so_removal_reverses_what_was_created(wired):
    wired.hookup_deps.gateway = FakeGateway(fail=True)
    with pytest.raises(HTTPException) as error:
        _add(wired)
    receipt = wired.state.evidence[error.value.detail["receipt_ref"]]
    assert receipt.outcome == "failed" and receipt.attributes["profile_arn"] == PROFILE
    assert "cannot invoke the profile" in receipt.attributes["failure"] and not wired.policies.published
    wired.service.remove("uc2", RemoveModel(receipt_ref=receipt.evidence_ref, reason="clean up"), "user:controller")
    assert wired.bedrock.deleted == [PROFILE] and not wired.policies.removed


def _direct(wired, **overrides):
    event = {"step": "model_target", "use_case_id": "uc2", "system_profile_arn": SYSTEM, "attempt": 1,
             "profile_arn": PROFILE, "receipt_ref": "model-route:uc2:0000000000:1", **overrides}
    return hookup_lambda.dispatch(event, wired.hookup_deps)


def test_a_direct_invoke_of_model_target_without_a_console_approval_is_refused(wired):
    with pytest.raises(hookup_flow.ApprovalMissing, match="no Control approval"):
        _direct(wired)
    assert not wired.gateway.created


def test_a_direct_invoke_that_differs_from_the_approval_or_outlives_the_record_version_is_refused(wired):
    added = _add(wired)
    (call,) = wired.gateway.created  # the Console's own add passed its approval
    with pytest.raises(hookup_flow.ApprovalMissing, match="does not match the approval"):
        _direct(wired, receipt_ref=added.receipt_ref, profile_arn=PROFILE.replace("abc123", "zzz999"))
    wired.state.use_cases["uc2"] = wired.state.use_case_versions["uc2@000002"].model_copy(update={"status": "approved"})
    with pytest.raises(hookup_flow.ApprovalMissing, match="names record version 1"):
        _direct(wired, receipt_ref=added.receipt_ref)
    remove = {"step": "model_target_remove", "use_case_id": "uc2", "target_id": "TGT0000001",
              "receipt_ref": f"{added.receipt_ref}:removed"}
    with pytest.raises(hookup_flow.ApprovalMissing, match="no Control approval"):
        hookup_lambda.dispatch(remove, wired.hookup_deps)
    assert len(wired.gateway.created) == 1 and not wired.gateway.deleted


def test_a_direct_invoke_of_the_profile_steps_without_a_matching_console_approval_is_refused(wired):
    event = {"step": "model_profile", "use_case_id": "uc2", "system_profile_arn": SYSTEM, "attempt": 1,
             "receipt_ref": "model-route:uc2:0000000000:1:profile"}
    with pytest.raises(hookup_flow.ApprovalMissing, match="no Control approval"):
        provisioning_lambda.dispatch(event, wired.provisioning_deps)
    added = _add(wired)
    assert len(wired.bedrock.created) == 1  # the Console's own add passed its approval
    with pytest.raises(hookup_flow.ApprovalMissing, match="does not match the approval"):
        provisioning_lambda.dispatch({**event, "receipt_ref": f"{added.receipt_ref}:profile", "attempt": 2},
                                     wired.provisioning_deps)
    remove = {"step": "model_profile_remove", "use_case_id": "uc2", "profile_arn": PROFILE,
              "receipt_ref": f"{added.receipt_ref}:removed:profile"}
    with pytest.raises(hookup_flow.ApprovalMissing, match="no Control approval"):
        provisioning_lambda.dispatch(remove, wired.provisioning_deps)
    wired.provisioning_deps.approvals = None  # no approval table wired: refused, never skipped
    with pytest.raises(hookup_flow.ApprovalMissing):
        provisioning_lambda.dispatch({**event, "receipt_ref": f"{added.receipt_ref}:profile"}, wired.provisioning_deps)
    assert len(wired.bedrock.created) == 1 and not wired.bedrock.deleted
