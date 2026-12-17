"""Local and isolated rungs for the E1 shared-platform flow (plan WP EXE-3, gaps 56, 67, 32).

Hermetic: fake CloudFormation, fake Gateway control client and a fake signer. No network.
The UpdateGateway round-trip and the KMS condition tests this WP reuses live in
``test_shared_gateway.py`` and ``test_shared_gateway_kms.py``.
"""
import base64
from datetime import UTC, datetime

import pytest
from botocore.exceptions import ClientError

from agentic_harness.core.control_bundle import ControlBundle, IdentityRules, InterceptorRef
from agentic_harness.core.control_catalog import (
    CiCdBaseline,
    CiGate,
    ControlCatalog,
    McpServerEntry,
    RegistryLifecycle,
    ToolPolicyRef,
)
from apps.console.api.tests.aws_shapes import shaped
from aigp_console_api.build_review import IamAnalysisReport, IamCheck, IamFinding, RuleStatus
from aigp_console_api.onboarding import e1_flow as e1
from aigp_console_api.onboarding.hookup_flow import PreflightFailed

T0 = datetime(2026, 11, 5, 9, 0, tzinfo=UTC)
ACCOUNT, REGION = "111122223333", "us-west-2"
KEY = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/22222222-2222-2222-2222-222222222222"
GATEWAY_ARN = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:gateway/aigp-np-gw-ab123"
VAULT = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:token-vault/default/oauth2credentialprovider/obo"
OTHER = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:apikeycredentialprovider/p"
RECORD = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:registry/r1"
PLAN = "sha256:" + "c" * 64


# --- fakes -----------------------------------------------------------------------------------------


@shaped("cloudformation")
class FakeCfn:
    """Stacks by name; ``create_stack`` completes at once with the outputs it was given."""

    def __init__(self, stacks=None, outputs_on_create=None):
        self.stacks = dict(stacks or {})
        self.outputs_on_create = outputs_on_create or {}
        self.calls = []

    def describe_stacks(self, StackName):
        self.calls.append(("describe_stacks", StackName))
        if StackName not in self.stacks:
            raise ClientError({"Error": {"Code": "ValidationError", "Message": f"Stack with id {StackName} does not exist"}},
                              "DescribeStacks")
        return {"Stacks": [self.stacks[StackName]]}

    def create_stack(self, **request):
        self.calls.append(("create_stack", request["StackName"]))
        self.stacks[request["StackName"]] = stack(request["StackName"], self.outputs_on_create[request["StackName"]],
                                                  {item["ParameterKey"]: item["ParameterValue"]
                                                   for item in request["Parameters"]})

    def get_waiter(self, _name):
        return type("Waiter", (), {"wait": lambda self, **_: None})()


def stack(name, outputs, parameters, status="CREATE_COMPLETE"):
    return {"StackName": name, "StackStatus": status,
            "Outputs": [{"OutputKey": key, "OutputValue": value} for key, value in outputs.items()],
            "Parameters": [{"ParameterKey": key, "ParameterValue": value} for key, value in parameters.items()]}


@shaped("bedrock-agentcore-control")
class FakeGateway:
    def __init__(self, targets=()):
        self.targets = {item["name"]: item for item in targets}
        self.created = []

    def list_gateway_targets(self, gatewayIdentifier):
        return {"items": list(self.targets.values())}

    def create_gateway_target(self, **request):
        self.created.append(request)
        self.targets[request["name"]] = {"name": request["name"], "targetId": f"t-{len(self.targets)}", "status": "READY"}


class FakeSigner:
    key_id, algorithm = "arn:aws:kms:us-west-2:111122223333:key/sign", "ECDSA_SHA_256"

    def __init__(self):
        self.payloads = []

    def sign(self, payload):
        self.payloads.append(payload)
        return b"sig"


class DictStep:
    """A step over a dict; ``broken`` makes read-back fail, ``boom`` makes create raise."""

    def __init__(self, name, live=None, *, outputs=None, broken=False, boom=False, frozen=()):
        self.name, self.live, self.outputs = name, live, outputs or {f"{name}_ref": name}
        self.broken, self.boom, self._frozen, self.creates = broken, boom, list(frozen), 0

    def read(self, state):
        return self.live

    def frozen(self, observed, state):
        return self._frozen

    def problems(self, observed, state):
        return ["broken"] if self.broken else []

    def create(self, state):
        self.creates += 1
        if self.boom:
            raise RuntimeError("create failed")
        self.live, self.broken = dict(self.outputs), False


def steps(**overrides):
    names = e1.setup_order()
    return {name: overrides.get(name) or DictStep(name, {f"{name}_ref": name}) for name in names}


# --- setup and teardown order (F5.2, F11.3) ----------------------------------------------------------


def test_setup_order_is_role_gateway_targets_policies_interceptors():
    assert e1.setup_order() == ("execution_role", "gateway", "targets", "policies", "interceptors")


def test_teardown_removes_the_interceptor_stack_before_the_gateway_and_its_role():
    order = e1.teardown_order()
    assert order.index("interceptors") < order.index("gateway") < order.index("execution_role")


def test_a_cycle_or_unknown_dependency_in_the_order_fails_closed():
    with pytest.raises(ValueError, match="cycle"):
        e1.setup_order({"a": ("b",), "b": ("a",)})
    with pytest.raises(ValueError, match="unknown"):
        e1.setup_order({"a": ("missing",)})


# --- adopt the AIGP demo Gateway: zero create calls, signed facts receipt -----------------------------


def test_the_flow_on_an_existing_gateway_makes_zero_create_calls_and_signs_the_facts_receipt():
    run = e1.run_e1(steps())
    assert run.created == () and e1.zero_creates(run)[0].status is RuleStatus.MET
    assert run.calls == tuple(f"read:{name}" for name in e1.setup_order())
    signer = FakeSigner()
    signed = e1.sign_facts(run, plan_digest=PLAN, account_id=ACCOUNT, region=REGION, release_seq=1, attempt_seq=1,
                           observed_at=T0, signer=signer)
    assert signer.payloads == [e1.SignedFactsReceipt.payload(signed.receipt, run.calls)]
    assert base64.b64decode(signed.signature) == b"sig" and signed.receipt.stage == "e1"
    assert {fact.name for fact in signed.receipt.facts} == {f"{name}_ref" for name in e1.setup_order()}
    assert signed.digest.startswith("sha256:")


def test_outputs_pass_to_later_steps_as_typed_state():
    seen = {}

    class Reader(DictStep):
        def read(self, state):
            seen.update(state)
            return super().read(state)

    e1.run_e1(steps(targets=Reader("targets", {"t": "1"}), gateway=DictStep("gateway", {"GatewayId": "gw-1"})))
    assert seen == {"execution_role_ref": "execution_role", "GatewayId": "gw-1"}


def test_a_failed_read_back_is_the_only_path_to_a_re_create_and_needs_approval():
    gateway = DictStep("gateway", {"GatewayId": "gw-1"}, broken=True)
    with pytest.raises(e1.ReadBackFailed, match="gateway does not verify"):
        e1.run_e1(steps(gateway=gateway))
    assert gateway.creates == 0
    run = e1.run_e1(steps(gateway=gateway), approved_recreate=frozenset({"gateway"}))
    assert gateway.creates == 1 and run.created == ("gateway",)
    assert e1.zero_creates(run)[0].status is RuleStatus.MISSING


def test_a_change_of_create_time_only_values_is_refused_even_with_recreate_approved():
    gateway = DictStep("gateway", {"GatewayId": "gw-1"}, frozen=["PlatformEncryptionKeyArn differs"])
    with pytest.raises(PreflightFailed, match="create-time-only"):
        e1.run_e1(steps(gateway=gateway), approved_recreate=frozenset({"gateway"}))
    assert gateway.creates == 0


def test_a_missing_step_fails_closed_before_any_call():
    with pytest.raises(PreflightFailed, match="no E1 step for policies"):
        e1.run_e1({name: step for name, step in steps().items() if name != "policies"})


# --- fresh account and the compensation path ----------------------------------------------------------


def test_fresh_account_creates_every_step_in_order():
    fresh = {name: DictStep(name) for name in e1.setup_order()}
    run = e1.run_e1(fresh)
    assert run.created == e1.setup_order()
    assert [call for call in run.calls if call.startswith("create:")] == [f"create:{n}" for n in e1.setup_order()]


def test_a_failure_after_a_create_compensates_and_stops_for_a_human_rerun():
    compensated = []
    fresh = {name: DictStep(name) for name in e1.setup_order()}
    fresh["policies"] = DictStep("policies", boom=True)
    with pytest.raises(e1.HumanRerunRequired) as stopped:
        e1.run_e1(fresh, compensate=compensated.append)
    assert compensated and stopped.value.calls[-1] == "compensate"
    assert fresh["interceptors"].creates == 0  # nothing after the failure ran, no blind retry


def test_a_failure_before_any_create_raises_as_is_without_compensation():
    compensated = []
    with pytest.raises(e1.ReadBackFailed):
        e1.run_e1(steps(gateway=DictStep("gateway", {"x": "1"}, broken=True)), compensate=compensated.append)
    assert compensated == []


# --- CloudFormation-backed steps --------------------------------------------------------------------


def gateway_step(cfn, key=KEY, name="aigp-np-gw"):
    return e1.StackStep("gateway", cfn, stack_name="aigp-np-shared-services", template_url="https://b.s3/t",
                        parameters=lambda state: {"GatewayName": name, "PlatformEncryptionKeyArn": key},
                        required_outputs=("GatewayId", "GatewayArn"),
                        frozen_parameters=("GatewayName", "PlatformEncryptionKeyArn"), client_token="tok")


def test_stack_step_adopts_a_complete_stack_with_zero_create_calls():
    outputs = {"GatewayId": "gw-1", "GatewayArn": GATEWAY_ARN}
    cfn = FakeCfn({"aigp-np-shared-services": stack("s", outputs, {"GatewayName": "aigp-np-gw",
                                                                   "PlatformEncryptionKeyArn": KEY})})
    run = e1.run_e1(steps(gateway=gateway_step(cfn)))
    assert run.state["GatewayId"] == "gw-1" and not [c for c in cfn.calls if c[0] == "create_stack"]


@pytest.mark.parametrize("change", [{"key": KEY.replace("2222", "9999")}, {"name": "aigp-np-gw2"}])
def test_a_change_of_kms_key_arn_or_gateway_name_is_refused_in_preflight(change):
    cfn = FakeCfn({"aigp-np-shared-services": stack("s", {"GatewayId": "gw-1", "GatewayArn": GATEWAY_ARN},
                                                    {"GatewayName": "aigp-np-gw", "PlatformEncryptionKeyArn": KEY})})
    with pytest.raises(PreflightFailed, match="create-time-only"):
        e1.run_e1(steps(gateway=gateway_step(cfn, **change)))
    assert not [c for c in cfn.calls if c[0] == "create_stack"]


def test_stack_step_creates_an_absent_stack_and_reads_it_back():
    cfn = FakeCfn(outputs_on_create={"aigp-np-shared-services": {"GatewayId": "gw-2", "GatewayArn": GATEWAY_ARN}})
    run = e1.run_e1(steps(gateway=gateway_step(cfn)))
    assert run.created == ("gateway",) and run.state["GatewayId"] == "gw-2"


def test_a_refusing_before_create_hook_blocks_the_stack_write():
    cfn = FakeCfn(outputs_on_create={"aigp-np-shared-services": {"GatewayId": "gw-2", "GatewayArn": GATEWAY_ARN}})
    step = gateway_step(cfn)

    def refuse(parameters):
        assert parameters["GatewayName"] == "aigp-np-gw"
        raise ValueError("Bootstrap receipt/deadline must be fresh")

    step._before = refuse
    with pytest.raises(e1.HumanRerunRequired, match="fresh"):  # a create was attempted, so it stops for a human
        e1.run_e1(steps(gateway=step))
    assert not [c for c in cfn.calls if c[0] == "create_stack"]


def test_stack_step_with_a_failed_status_does_not_verify():
    cfn = FakeCfn({"aigp-np-shared-services": stack("s", {"GatewayId": "gw-1", "GatewayArn": GATEWAY_ARN},
                                                    {"GatewayName": "aigp-np-gw", "PlatformEncryptionKeyArn": KEY},
                                                    status="UPDATE_ROLLBACK_COMPLETE")})
    with pytest.raises(e1.ReadBackFailed, match="UPDATE_ROLLBACK_COMPLETE"):
        e1.run_e1(steps(gateway=gateway_step(cfn)))


# --- shared MCP servers and Token Vault on-behalf-of (gap 32) -----------------------------------------


def the_bundle(**changes):
    return ControlBundle(**{**dict(bundle_id="hub", version=3, scope_ref="hub:aigp",
                                   identity=IdentityRules(on_behalf_of_allowed=True)), **changes})


def hub(*servers):
    bundle = the_bundle()
    return ControlCatalog(bundle_ref=bundle.ref, bundle_digest=bundle.digest, level="hub", allowed_regions=(REGION,),
                          ci_cd=CiCdBaseline(ci_required_gates=(CiGate.TESTS,), cd_stages=("dev",),
                                             flow_steps=("preflight",), promotion_approval_required=True,
                                             rollback_rule_ref="rollback:v1", retirement_rule_ref="retire:v1"),
                          mcp_servers=tuple(
        McpServerEntry(**{**dict(level="hub", endpoint="https://mcp.example.com/mcp", registry_record_arn=RECORD,
                                 tool_policies=(ToolPolicyRef(tool_name="search", engine="cedar",
                                                              policy_ref="policy:search"),)), **server})
        for server in servers))


def test_approved_hub_servers_become_targets_and_on_behalf_of_uses_token_exchange():
    catalog = hub({"server_id": "docs"}, {"server_id": "draft", "lifecycle": RegistryLifecycle.DRAFT})
    (target,) = e1.shared_mcp_targets(catalog, the_bundle(), credential_providers={"docs": VAULT},
                                      on_behalf_of=frozenset({"docs"}), region=REGION)
    request = e1.shared_target_request("gw-1", target, plan_digest=PLAN, on_behalf_of=True)
    provider = request["credentialProviderConfigurations"][0]["credentialProvider"]["oauthCredentialProvider"]
    assert provider == {"providerArn": VAULT, "scopes": [], "grantType": "TOKEN_EXCHANGE"}
    assert target.target_name == "hub-docs"


def test_on_behalf_of_needs_the_bundle_rule_and_a_token_vault_provider():
    catalog = hub({"server_id": "docs"})
    with pytest.raises(ValueError, match="does not allow on-behalf-of"):
        e1.shared_mcp_targets(catalog, the_bundle(identity=IdentityRules()), credential_providers={"docs": VAULT},
                              on_behalf_of=frozenset({"docs"}), region=REGION)
    with pytest.raises(ValueError, match="Token Vault"):
        e1.shared_mcp_targets(catalog, the_bundle(), credential_providers={"docs": OTHER},
                              on_behalf_of=frozenset({"docs"}), region=REGION)
    with pytest.raises(ValueError, match="no outbound credential provider"):
        e1.shared_mcp_targets(catalog, the_bundle(), credential_providers={}, on_behalf_of=frozenset(), region=REGION)


def test_spoke_catalogs_are_refused_for_shared_servers():
    bundle = the_bundle()
    spoke = ControlCatalog(bundle_ref=bundle.ref, bundle_digest=bundle.digest, level="spoke")
    with pytest.raises(ValueError, match="hub catalog"):
        e1.shared_mcp_targets(spoke, bundle, credential_providers={}, on_behalf_of=frozenset(), region=REGION)


def test_targets_step_adopts_existing_targets_and_creates_only_absent_ones_once():
    (target,) = e1.shared_mcp_targets(hub({"server_id": "docs"}), the_bundle(), credential_providers={"docs": VAULT},
                                      on_behalf_of=frozenset(), region=REGION)
    existing = FakeGateway([{"name": "hub-docs", "targetId": "t-0", "status": "READY"}])
    run = e1.run_e1(steps(targets=e1.TargetsStep(existing, (target,), plan_digest=PLAN, on_behalf_of=frozenset()),
                          gateway=DictStep("gateway", {"GatewayId": "gw-1"})))
    assert existing.created == [] and run.state["Target:docs"] == "t-0"
    fresh = FakeGateway()
    run = e1.run_e1(steps(targets=e1.TargetsStep(fresh, (target,), plan_digest=PLAN, on_behalf_of=frozenset()),
                          gateway=DictStep("gateway", {"GatewayId": "gw-1"})))
    assert len(fresh.created) == 1 and "grantType" not in str(fresh.created[0])


# --- D9 invoke grants, gap 67 IAM analysis, v13 analyzers ---------------------------------------------


def test_invoke_grants_come_from_the_bundle_and_are_scoped_to_the_gateway():
    function = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:aigp-request:3"
    bundle = the_bundle(interceptors=(InterceptorRef(function_arn=function, code_sha256="a" * 44),))
    (grant,) = e1.invoke_grants(bundle, gateway_arn=GATEWAY_ARN, account_id=ACCOUNT)
    assert grant["FunctionName"] == function and grant["SourceArn"] == GATEWAY_ARN
    assert grant == e1.invoke_grants(bundle, gateway_arn=GATEWAY_ARN, account_id=ACCOUNT)[0]  # stable statement id


def report(digest=PLAN, findings=()):
    return IamAnalysisReport(subject_kind="plan", subject_digest=digest, checks_run=(
        IamCheck.VALIDATE_POLICY, IamCheck.PERMISSIONS_BOUNDARY, IamCheck.ACCESS_NOT_GRANTED,
        IamCheck.UNUSED_ACCESS, IamCheck.EXTERNAL_ACCESS), denied_actions=("iam:CreateUser",), findings=findings)


def test_shared_plan_iam_analysis_is_report_only_in_demo_and_blocks_in_prod():
    finding = IamFinding(check=IamCheck.EXTERNAL_ACCESS, resource_ref="role/gw", issue_code="external")
    demo = e1.shared_plan_iam_results(report(findings=(finding,)), plan_digest=PLAN, iam_analysis="report")
    prod = e1.shared_plan_iam_results(report(findings=(finding,)), plan_digest=PLAN, iam_analysis="block")
    (external_demo,) = [item for item in demo if item.rule_id == "iam:external_access"]
    (external_prod,) = [item for item in prod if item.rule_id == "iam:external_access"]
    assert external_demo.status is RuleStatus.MISSING and not external_demo.blocking and external_prod.blocking


def test_an_iam_report_for_another_plan_counts_as_absent():
    results = e1.shared_plan_iam_results(report(digest="sha256:" + "d" * 64), plan_digest=PLAN, iam_analysis="report")
    assert all(item.status is RuleStatus.UNKNOWN for item in results)


def test_analyzer_requests_enable_external_and_unused_access():
    assert {item["type"] for item in e1.analyzer_requests(ACCOUNT)} == {"ACCOUNT", "ACCOUNT_UNUSED_ACCESS"}
