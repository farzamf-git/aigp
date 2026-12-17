"""G6a wiring for the AIGP agents (X-6b, X-12) and native registry approval (CTL-4).

An offline IAM simulation of the rendered console.yaml policies, plus the SSM settings path that keeps
these values out of the 4 KB API Lambda environment.
"""
import base64
import hashlib
import importlib.util
import json
import os
import re
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

from aigp_console_api.aigp_agents.config import agent_ids, load_agent, load_profile
from aigp_console_api.hosted_settings import SETTINGS, apply_hosted_settings, parameter_name

ROOT = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location("agents_host", ROOT / "apps/console/infra/tools/host.py")
hosting = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hosting)
TEMPLATE = hosting.load_planned_template()  # the Console API role's policies rendered from the catalog (T3.1)
ACCOUNT, REGION, STACK = "123456789012", "us-west-2", "aigp-np-console"
PRIMARY, FALLBACK = "us.anthropic.claude-haiku-5-5", "us.anthropic.claude-opus-5-5"
PROFILE = f"arn:aws:bedrock:{REGION}:{ACCOUNT}:inference-profile/{PRIMARY}"
FALLBACK_PROFILE = f"arn:aws:bedrock:{REGION}:{ACCOUNT}:inference-profile/{FALLBACK}"
REGISTRY = f"arn:aws:agent-registry:{REGION}:{ACCOUNT}:registry/devregistry01"
TEST_REGISTRY = f"arn:aws:agent-registry:{REGION}:{ACCOUNT}:registry/testregistry"
REGISTRY_KEY = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/0b3a7c2e-1111-4222-8333-944455556666"
CONFIGURED = {
    "AigpAgentsPrimaryModelId": PRIMARY, "AigpAgentsFallbackModelId": FALLBACK,
    "AigpAgentsGatewayUrl": "https://aigp-np-gw-abc123.gateway.bedrock-agentcore.us-west-2.amazonaws.com/mcp",
    "AigpAgentsGuardrailId": "hubguard01", "AigpAgentsGuardrailVersion": "3",
    "AigpSecurityAgentSpaceId": "space-1", "AigpDevOpsAgentSpaceId": "ops-1", "AigpDevOpsAgentRegion": "us-east-1",
    "StageRegistryArns": [REGISTRY, TEST_REGISTRY],
    "StageRegistryKeyArn": REGISTRY_KEY,
}
POLICIES = ("AigpAgentsReadOnlyPolicy", "AigpAgentsCatalogLookupsManagedPolicy", "AigpAgentsGatewayPolicy",
            "AgentRegistryRecordsManagedPolicy")
# The live aigp-np-console keys (np-register-snapshot.json): the hook-up kit key and the Control bundle key.
STACK_KEYS = {"ConsoleCandidateKey": f"arn:aws:kms:{REGION}:{ACCOUNT}:key/11111111-0000-4000-8000-000000000002",
              "ControlBundleSigningKey": f"arn:aws:kms:{REGION}:{ACCOUNT}:key/11111111-0000-4000-8000-000000000003",
              "ConsoleKey": f"arn:aws:kms:{REGION}:{ACCOUNT}:key/0c0e0000-0000-4000-8000-000000000001"}
# The live state table name (aigp-np-console, read 2026-11-10); other stack resources render as stand-in ARNs.
STATE_TABLE = "aigp-np-console-ConsoleStateTable-EXAMPLETBL2"
STACK_ARNS = {**STACK_KEYS, "ConsoleStateTable": f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/{STATE_TABLE}"}
VIA_DYNAMODB = {"kms:ViaService": f"dynamodb.{REGION}.amazonaws.com"}


def render(values, policies=POLICIES, role_policies=()):
    """Render the Console template's IAM policies with the given parameter values."""
    params = {name: str(spec.get("Default", "")) for name, spec in TEMPLATE["Parameters"].items()}
    params.update({"AWS::Partition": "aws", "AWS::Region": REGION, "AWS::AccountId": ACCOUNT,
                   "AWS::StackName": STACK, "AWS::URLSuffix": "amazonaws.com", **values})
    params["ConsoleApiRole"] = "ConsoleApiRole"

    def sub(text, extra=None):
        names = {**params, **(extra or {})}
        return re.sub(r"\$\{([^}]+)\}", lambda match: names[match[1]] if match[1] in names else attribute(*match[1].split(".")), text)

    def attribute(name, field):
        assert field == "Arn" and name in TEMPLATE["Resources"], name
        return STACK_ARNS.get(name, f"arn:aws:stand-in:{REGION}:{ACCOUNT}:{name}")

    def resolve(value):
        if isinstance(value, list):
            return [result for item in value if (result := resolve(item)) is not None]
        if not isinstance(value, dict):
            return value
        if set(value) == {"Ref"}:
            name = value["Ref"]
            if name == "AWS::NoValue":
                return None
            return params[name] if name in params or name not in TEMPLATE["Resources"] else attribute(name, "Arn")
        if set(value) == {"Fn::Sub"}:
            body = value["Fn::Sub"]
            return sub(body) if isinstance(body, str) else sub(body[0], {k: resolve(v) for k, v in body[1].items()})
        if set(value) == {"Fn::Equals"}:
            left, right = resolve(value["Fn::Equals"])
            return left == right
        if set(value) == {"Fn::And"}:
            return all(resolve(item) for item in value["Fn::And"])
        if set(value) == {"Fn::Not"}:
            return not resolve(value["Fn::Not"][0])
        if set(value) == {"Fn::Split"}:
            delimiter, text = resolve(value["Fn::Split"])
            return text.split(delimiter)
        if set(value) == {"Fn::GetAtt"}:
            return attribute(*value["Fn::GetAtt"])
        if set(value) == {"Fn::Join"}:
            delimiter, items = value["Fn::Join"]
            return delimiter.join(resolve(items))
        if set(value) == {"Fn::Select"}:
            index, items = resolve(value["Fn::Select"])
            return items[int(index)]
        if set(value) == {"Fn::If"}:
            name, yes, no = value["Fn::If"]
            return resolve(yes if resolve(TEMPLATE["Conditions"][name]) else no)
        return {key: resolve(item) for key, item in value.items()}

    statements = []
    for name in policies:
        resource = TEMPLATE["Resources"][name]
        if "Condition" in resource and not resolve(TEMPLATE["Conditions"][resource["Condition"]]):
            continue
        assert resource["Properties"]["Roles"] == [{"Ref": "ConsoleApiRole"}]
        statements += resolve(resource["Properties"]["PolicyDocument"]["Statement"])
    for item in TEMPLATE["Resources"]["ConsoleApiRole"]["Properties"]["Policies"]:
        raw = item["Fn::If"][1] if "Fn::If" in item else item
        if raw["PolicyName"] in role_policies and (policy := resolve(item)) is not None:
            statements += policy["PolicyDocument"]["Statement"]
    return statements, resolve(TEMPLATE["Resources"]["AigpAgentsSettings"]["Properties"])


def as_list(value):
    """Wrap a single value in a list."""
    return value if isinstance(value, list) else [value]


def _matches(operator, value, expected):
    if operator in {"StringEquals", "ArnEquals"}:
        return value in expected
    if operator in {"StringLike", "ArnLike"}:
        return any(fnmatchcase(value, item) for item in expected)
    raise AssertionError(f"no evaluator for condition operator {operator}")  # fail closed on a new operator


def _condition_holds(operator, key, expected, context):
    """IAM condition semantics for the operators our templates use; a missing key fails all but ForAllValues/Null."""
    expected, present = [str(item) for item in as_list(expected)], key in context
    if operator == "Null":
        return expected == [str(not present).lower()]
    qualifier, _, base = operator.rpartition(":")
    values = as_list(context.get(key, []))
    if qualifier == "ForAllValues":  # vacuously true on a missing key: pair it with Null false
        return all(_matches(base, value, expected) for value in values)
    assert not qualifier, f"no evaluator for condition qualifier {qualifier}"
    return present and len(values) == 1 and _matches(base, values[0], expected)


def allowed(statements, action, resource, context=None):
    """Identity-policy evaluation of Allow statements with their conditions; an unconditional Deny that matches wins."""
    context = context or {}
    denied = [item for item in statements if item["Effect"] == "Deny"]
    assert all("Condition" not in item for item in denied)
    if any(fnmatchcase(action, a) and fnmatchcase(resource, r) for item in denied
           for a in as_list(item["Action"]) for r in as_list(item["Resource"])):
        return False
    for statement in (item for item in statements if item["Effect"] == "Allow"):
        assert "NotAction" not in statement and "NotResource" not in statement
        if not any(fnmatchcase(action, item) for item in as_list(statement["Action"])):
            continue
        if not any(fnmatchcase(resource, item) for item in as_list(statement["Resource"])):
            continue
        if all(_condition_holds(operator, key, expected, context)
               for operator, block in statement.get("Condition", {}).items() for key, expected in block.items()):
            return True
    return False


@pytest.fixture(scope="module")
def configured():
    return render(CONFIGURED)[0]


def test_agent_runner_reaches_its_models_guardrail_and_preview_spaces_only(configured):
    assert allowed(configured, "bedrock:InvokeModel", PROFILE)
    assert allowed(configured, "bedrock:InvokeModel", FALLBACK_PROFILE)
    model = "arn:aws:bedrock:us-east-2::foundation-model/anthropic.claude-haiku-5-5"
    assert allowed(configured, "bedrock:InvokeModel", model, {"bedrock:InferenceProfileArn": PROFILE})
    assert not allowed(configured, "bedrock:InvokeModel", model)  # never directly, only through a profile
    other = f"arn:aws:bedrock:{REGION}:{ACCOUNT}:inference-profile/us.other.model"
    assert not allowed(configured, "bedrock:InvokeModel", other)
    assert not allowed(configured, "bedrock:InvokeModel", model, {"bedrock:InferenceProfileArn": other})
    guardrail = f"arn:aws:bedrock:{REGION}:{ACCOUNT}:guardrail/"
    assert allowed(configured, "bedrock:ApplyGuardrail", guardrail + "hubguard01")
    assert not allowed(configured, "bedrock:ApplyGuardrail", guardrail + "other")
    assert allowed(configured, "bedrock-agentcore:InvokeGateway",
                   f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:gateway/aigp-np-gw-abc123")
    assert not allowed(configured, "bedrock-agentcore:InvokeGateway",
                       f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:gateway/aigp-shared-gateway")
    assert allowed(configured, "securityagent:ListFindings", f"arn:aws:securityagent:us-east-1:{ACCOUNT}:agent-space/space-1")
    assert not allowed(configured, "securityagent:ListFindings", f"arn:aws:securityagent:{REGION}:{ACCOUNT}:agent-space/space-1")
    assert not allowed(configured, "securityagent:StartCodeReviewJob", f"arn:aws:securityagent:us-east-1:{ACCOUNT}:agent-space/space-1")
    assert allowed(configured, "aidevops:ListRecommendations", f"arn:aws:aidevops:us-east-1:{ACCOUNT}:agentspace/ops-1")
    assert not allowed(configured, "aidevops:ListRecommendations", f"arn:aws:aidevops:us-east-1:{ACCOUNT}:agentspace/ops-2")


def test_registry_approval_reads_and_approves_in_the_stage_registries_only_and_never_submits(configured):
    record = REGISTRY + "/record/rec-1"
    # Every call AgentRegistryReleases makes: get_record and update_status, in each stage registry, and the
    # registries' own aigp:stage tags (ListTagsForResource on the registries, not their records).
    for registry in (REGISTRY, TEST_REGISTRY):
        for action in ("GetRegistryRecord", "UpdateRegistryRecordStatus"):
            assert allowed(configured, f"agent-registry:{action}", registry + "/record/rec-1"), action
        assert allowed(configured, "agent-registry:ListTagsForResource", registry)
    assert not allowed(configured, "agent-registry:ListTagsForResource", record)
    other = f"arn:aws:agent-registry:{REGION}:{ACCOUNT}:registry/someone-else"
    assert not allowed(configured, "agent-registry:UpdateRegistryRecordStatus", other + "/record/rec-1")
    # Build creates and submits; the approving role cannot, so it never approves its own submission (two-person).
    for action in ("CreateRegistryRecord", "UpdateRegistryRecord", "SubmitRegistryRecordForApproval",
                   "DeleteRegistryRecord", "DeleteRegistry", "CreateRegistry", "UpdateRegistry"):
        assert not allowed(configured, f"agent-registry:{action}", record)
    # np 16 Nov: the registries forward the caller to KMS (FAS), so the reads and the status update need the key,
    # only through the Agent Registry and only under a stage registry's encryption context.
    via = {"kms:ViaService": f"agent-registry.{REGION}.amazonaws.com"}
    for action in ("kms:Decrypt", "kms:GenerateDataKey"):
        for registry in (REGISTRY, TEST_REGISTRY):
            context = via | {"kms:EncryptionContext:aws:agent-registry:registry-arn": registry}
            assert allowed(configured, action, REGISTRY_KEY, context), action
        assert not allowed(configured, action, REGISTRY_KEY, {"kms:EncryptionContext:aws:agent-registry:registry-arn": REGISTRY})
        assert not allowed(configured, action, REGISTRY_KEY, via | {"kms:EncryptionContext:aws:agent-registry:registry-arn": other})
        assert not allowed(configured, f"agent-registry:{action}", REGISTRY)


def test_registry_search_reads_the_stage_registries_only(configured):
    # Every call AgentCoreRegistryAdapter.search makes for the registry_search agent (DR40).
    other = f"arn:aws:agent-registry:{REGION}:{ACCOUNT}:registry/someone-else"
    for action in ("SearchDiscoverableRegistryRecords", "ListDiscoverableRegistryRecords"):
        for registry in (REGISTRY, TEST_REGISTRY):
            assert allowed(configured, f"agent-registry:{action}", registry), action
        assert not allowed(configured, f"agent-registry:{action}", other), action
    for registry in (REGISTRY, TEST_REGISTRY):
        assert allowed(configured, "agent-registry:GetDiscoverableRegistryRecord", registry + "/record/rec-1")
    assert not allowed(configured, "agent-registry:GetDiscoverableRegistryRecord", other + "/record/rec-1")


@pytest.mark.parametrize(("action", "resource"), [
    ("bedrock:GetFoundationModel", "arn:aws:bedrock:us-east-1::foundation-model/anthropic.claude-haiku-5-5"),
    ("bedrock:GetInferenceProfile", PROFILE),
    ("bedrock:ListTagsForResource", PROFILE),
    ("lambda:GetFunctionConfiguration", f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:interceptor"),
    ("lambda:GetFunctionConcurrency", f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:interceptor"),
    ("logs:DescribeLogGroups", "*"),
    ("cloudtrail:GetTrail", f"arn:aws:cloudtrail:{REGION}:{ACCOUNT}:trail/org"),
    ("cognito-idp:DescribeUserPool", f"arn:aws:cognito-idp:{REGION}:{ACCOUNT}:userpool/us-west-2_abc"),
])
def test_catalog_lookups_read_in_this_account_only(action, resource):
    statements = render({})[0]
    assert allowed(statements, action, resource)
    if ACCOUNT in resource:
        assert not allowed(statements, action, resource.replace(ACCOUNT, "999999999999"))


def test_catalog_key_lookups_describe_only_the_platform_key():
    key = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/00000000-0000-0000-0000-000000000001"
    engine = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:policy-engine/aigp_np_routes-abc"
    statements = render({"GatewayPolicyEngineArn": engine, "GatewayPolicyEngineKeyArn": key},
                        policies=(*POLICIES, "GatewayPolicyPublisherPolicy", "GatewayPolicyPublisherManagedPolicy"))[0]
    assert allowed(statements, "kms:DescribeKey", key)
    assert not allowed(statements, "kms:DescribeKey", key.replace("0001", "0002"))
    # Without an engine the publisher policy (condition HasGatewayPolicyEngine) is absent: no DescribeKey at all.
    assert TEMPLATE["Resources"]["GatewayPolicyPublisherPolicy"]["Condition"] == "HasGatewayPolicyEngine"
    assert not any("kms:DescribeKey" in as_list(item["Action"]) for item in render({})[0])


def test_catalog_key_set_is_the_platform_key_plus_any_key_tagged_as_a_use_case_key():
    """KMS-4, T8.11: a use case's key may be described by its tags (aigp:component = use-case-key with an
    aigp:use-case-ref), so a new use case needs no Console deploy; an untagged key is not granted."""
    key = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/00000000-0000-0000-0000-000000000001"
    use_case_key = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/00000000-0000-0000-0000-000000000003"
    engine = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:policy-engine/aigp_np_routes-abc"
    statements, properties = render({"GatewayPolicyEngineArn": engine, "GatewayPolicyEngineKeyArn": key},
                                    policies=(*POLICIES, "GatewayPolicyPublisherPolicy", "GatewayPolicyPublisherManagedPolicy"))
    tagged = {"aws:ResourceTag/aigp:component": "use-case-key", "aws:ResourceTag/aigp:use-case-ref": "use-case:second"}
    assert allowed(statements, "kms:DescribeKey", use_case_key, tagged) and allowed(statements, "kms:DescribeKey", key)
    assert not allowed(statements, "kms:DescribeKey", use_case_key, {"aws:ResourceTag/aigp:component": "use-case-key"})
    assert not allowed(statements, "kms:DescribeKey", key.replace("0001", "0002"))
    # T8.5b: the hosted setting names the platform key; the use case's key comes from its registry record.
    assert json.loads(properties["Value"])["AIGP_CONSOLE_CATALOG_KEY_ARNS"] == key


def test_unconfigured_stack_grants_no_model_preview_gateway_or_registry_access():
    statements, _ = render({})
    actions = {action for statement in statements for action in as_list(statement["Action"])}
    assert not actions & {"bedrock:InvokeModel", "bedrock:ApplyGuardrail", "bedrock-agentcore:InvokeGateway",
                          "securityagent:ListFindings", "aidevops:ListRecommendations"}
    assert not any(action.startswith("agent-registry:") for action in actions)


def test_no_policy_grants_writes_outside_the_registry_lifecycle(configured):
    for statement in configured:
        for action in as_list(statement["Action"]):
            service, _, name = action.partition(":")
            assert "*" not in action
            registry_key = statement.get("Condition", {}).get("StringEquals", {}).get("kms:ViaService", "").startswith("agent-registry.")
            assert service == "agent-registry" or (registry_key and action in {"kms:Decrypt", "kms:GenerateDataKey"}) or re.match(r"(Get|Describe|List|InvokeModel$|ApplyGuardrail$|InvokeGateway$)", name), action


def test_settings_parameter_carries_exactly_the_hosted_settings():
    _, properties = render(CONFIGURED)
    assert properties["Type"] == "String" and properties["Name"] == parameter_name(f"{STACK}-api")
    values = json.loads(properties["Value"])
    assert set(values) == SETTINGS
    assert values["AIGP_AGENT_REGISTRY_ARNS"] == f"{REGISTRY},{TEST_REGISTRY}"
    assert "AIGP_AGENTS_EVALUATIONS" not in values  # T10.4: the runner reads it from the verified hub head
    api = TEMPLATE["Resources"]["ConsoleApiFunction"]["Properties"]["Environment"]["Variables"]
    assert not SETTINGS & set(api)  # the API Lambda environment stays within 4 KB


def test_host_grants_the_model_profile_every_agent_uses():
    values = hosting.agent_model_parameters(TEMPLATE)
    profiles = {load_agent(name).model_profile for name in agent_ids()} - {None}
    assert profiles == {"assistive"}
    profile = load_profile("assistive")
    assert values == {"AigpAgentsPrimaryModelId": profile.primary, "AigpAgentsFallbackModelId": profile.fallback}


class FakeSsm:
    """Fake SSM client returning one value or raising it."""
    def __init__(self, value):
        self.value, self.names = value, []

    def get_parameter(self, Name):
        """Record the name and return the value, or raise it."""
        self.names.append(Name)
        if isinstance(self.value, Exception):
            raise self.value
        return {"Parameter": {"Value": self.value}}


def hosted(**extra):
    """The Lambda environment of the hosted Console API, with extra variables."""
    return {"AWS_LAMBDA_FUNCTION_NAME": f"{STACK}-api", "AIGP_CONSOLE_STATE_TABLE": "t", "AWS_REGION": REGION, **extra}


def test_hosted_api_fills_unset_settings_and_keeps_declared_overrides():
    values = dict.fromkeys(SETTINGS, "") | {"AIGP_AGENTS_EVALUATIONS": "on", "AIGP_AGENT_REGISTRY_ARNS": REGISTRY}
    environ, client = hosted(AIGP_AGENTS_EVALUATIONS="off"), FakeSsm(json.dumps(values))
    apply_hosted_settings(environ, client)
    assert client.names == [f"/aigp/console/{STACK}/agents"]
    assert environ["AIGP_AGENTS_EVALUATIONS"] == "off" and environ["AIGP_AGENT_REGISTRY_ARNS"] == REGISTRY
    assert "AIGP_AGENTS_GATEWAY_URL" not in environ  # empty means unset: the runner calls Bedrock Runtime


@pytest.mark.parametrize("environ", [{}, {"AWS_LAMBDA_FUNCTION_NAME": f"{STACK}-worker", "AIGP_CONSOLE_STATE_TABLE": "t"},
                                     {"AWS_LAMBDA_FUNCTION_NAME": f"{STACK}-api"}])
def test_local_and_other_functions_read_no_settings(environ):
    client = FakeSsm(RuntimeError("must not be called"))
    apply_hosted_settings(environ, client)
    assert client.names == []


@pytest.mark.parametrize("value", [RuntimeError("AccessDenied"), "not json", json.dumps({"AIGP_AGENTS_EVALUATIONS": "on"}),
                                   json.dumps(dict.fromkeys(SETTINGS, 1))])
def test_hosted_api_fails_closed_on_unreadable_or_malformed_settings(value):
    with pytest.raises((RuntimeError, ValueError)):
        apply_hosted_settings(hosted(), FakeSsm(value))


def test_reviewer_pools_ride_as_a_json_object():
    values = dict.fromkeys(SETTINGS, "") | {"AIGP_CONSOLE_REVIEWER_POOLS": {"application:reference": ["console-observer"]}}
    environ = hosted()
    apply_hosted_settings(environ, FakeSsm(json.dumps(values)))
    assert json.loads(environ["AIGP_CONSOLE_REVIEWER_POOLS"]) == {"application:reference": ["console-observer"]}
    with pytest.raises(RuntimeError):
        apply_hosted_settings(hosted(), FakeSsm(json.dumps(values | {"AIGP_TRY_AGENT_GATEWAY_URL": {}})))


def test_try_the_agent_settings_ride_in_the_parameter_and_reach_the_route():
    # BLD-3: the 4 KB Lambda environment is full, so both keys travel in AigpAgentsSettings.
    from aigp_console_api.try_agent_routes import gateway_from_environment

    url = "https://aigp-np-gw-abc.gateway.bedrock-agentcore.us-west-2.amazonaws.com/mcp"
    values = dict.fromkeys(SETTINGS, "") | {"AIGP_CONSOLE_REVIEWER_POOLS": {}, "AIGP_TRY_AGENT_GATEWAY_URL": url,
                                            "AIGP_TRY_AGENT_TARGETS": {"use-case:probe": "probe-runtime"}}
    environ = hosted()
    apply_hosted_settings(environ, FakeSsm(json.dumps(values)))
    records = {"use-case:probe": "probe-runtime"}  # T8.5b: the registry records' targets
    assert gateway_from_environment(environ, targets=records) == (url, records)
    assert gateway_from_environment(environ) is None  # no target map: the route answers 503


def test_host_reads_the_try_the_agent_url_from_the_deployed_gateway_output():
    config = hosting.environment_config("np")
    assert config["platform_from_outputs"]["TryAgentGatewayUrl"] == "aigp-np-gw-foundation/GatewayUrl"
    # The Gateway values come from the one foundation stack, so a pass sets all of them or none.
    gateway = {name: source for name, source in config["platform_from_outputs"].items()
               if not name.startswith(("Hookup", "Provisioning", "StageRegistry", "UseCaseKey", "GatewayOperator",
                                                "BuildSource"))}
    assert {source.split("/")[0] for source in gateway.values()} == {"aigp-np-gw-foundation"}
    url = "https://aigp-np-gw-abc.gateway.bedrock-agentcore.us-west-2.amazonaws.com/mcp"
    outputs = {source.split("/")[1]: "value" for source in gateway.values()}
    stacks = {"aigp-np-gw-foundation": {"Outputs": [{"OutputKey": key, "OutputValue": url if key == "GatewayUrl" else value}
                                                    for key, value in outputs.items()]}}
    assert hosting.platform_from_outputs(config, stacks.get)["TryAgentGatewayUrl"] == url
    assert hosting.platform_from_outputs(config, {}.get) == {}  # first Console pass: no Gateway yet
    with pytest.raises(ValueError, match="no output GatewayUrl"):
        hosting.platform_from_outputs(config, {"aigp-np-gw-foundation": {"Outputs": []}}.get)
    assert {"TryAgentGatewayUrl", "TryAgentTargetsJson"} <= hosting.PLATFORM_PARAMETERS <= set(TEMPLATE["Parameters"])


# --- EXE-1: the hosted hook-up routes, from the settings parameter host.py fills to the AWS calls -----------

# Live shapes read on 2026-11-10: aigp-np-hookup outputs; the approval table's CMK is the platform key aigp-np-console ConsoleKeyArn (T9.9).
HOOKUP_MACHINE = f"arn:aws:states:{REGION}:{ACCOUNT}:stateMachine:HookupFlow-EXAMPLEflow1"
HOOKUP_TABLE = "aigp-np-hookup-HookupTable-EXAMPLETBL1A"
HOOKUP_TABLE_KEY = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/11111111-0000-4000-8000-000000000001"
HOOKUP_STACKS = {
    "aigp-np-hookup": {"Outputs": [{"OutputKey": "HookupFlowArn", "OutputValue": HOOKUP_MACHINE},
                                   {"OutputKey": "HookupTableName", "OutputValue": HOOKUP_TABLE},
                                   {"OutputKey": "HookupTaskRoleArn", "OutputValue": "arn:aws:iam::1:role/t"},
                                   {"OutputKey": "HookupTaskFunctionArn",
                                    "OutputValue": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:task"}]},
    "aigp-np-console": {"Outputs": [{"OutputKey": "ConsoleKeyArn", "OutputValue": HOOKUP_TABLE_KEY}]},
}
HOOKUP_ROLE_POLICY = "HookupFlowConsole"  # inline on ConsoleApiRole, owned through the IAM module
STATE_ROLE_POLICY = "ConsoleState"  # the Console state table grants the routes also rely on


class HookupAws:
    """Step Functions, DynamoDB (the approval table) and KMS Verify; each call is recorded as (IAM action, resource)."""

    def __init__(self):
        self.calls, self.items, self.executions = [], {}, {}
        self.exceptions = type("Exceptions", (), {"ExecutionAlreadyExists": type("ExecutionAlreadyExists", (Exception,), {})})

    def client(self, service, region_name, config):
        """Return this fake for Step Functions or KMS in the test Region."""
        assert region_name == REGION and service in {"stepfunctions", "kms"}
        return self

    def resource(self, service, region_name, config):
        """Return this fake for DynamoDB in the test Region."""
        assert (service, region_name) == ("dynamodb", REGION)
        return self

    def Table(self, name):  # noqa: N802 - boto3 resource method name
        """Select the table and return this fake."""
        self.table = name
        return self

    def record(self, action, resource, context=None):
        """Record an IAM action on a resource for the policy check."""
        self.calls.append((action, resource, context or {}))

    def start_execution(self, stateMachineArn, name, input):  # noqa: N803, A002
        """Record StartExecution and keep the execution input."""
        self.record("states:StartExecution", stateMachineArn)
        arn = stateMachineArn.replace(":stateMachine:", ":execution:") + f":{name}"
        self.executions[arn] = input
        return {"executionArn": arn}

    def describe_execution(self, executionArn):  # noqa: N803
        """Record DescribeExecution and report it running with its input."""
        self.record("states:DescribeExecution", executionArn)
        return {"status": "RUNNING", "input": self.executions[executionArn]}

    def table_arn(self):
        """The selected table's ARN."""
        return f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/{self.table}"

    def get_item(self, Key, ConsistentRead):  # noqa: N803
        """Record GetItem and the table key decrypt, then return the item."""
        self.record("dynamodb:GetItem", self.table_arn())
        self.record("kms:Decrypt", HOOKUP_TABLE_KEY, VIA_DYNAMODB)  # DynamoDB uses the table's CMK for the caller
        item = self.items.get((Key["pk"], Key["sk"]))
        return {"Item": dict(item)} if item else {}

    def put_item(self, Item, ConditionExpression, ExpressionAttributeValues=None):  # noqa: N803
        """Record PutItem and the key use, then create the item."""
        self.record("dynamodb:PutItem", self.table_arn())
        self.record("kms:GenerateDataKey", HOOKUP_TABLE_KEY, VIA_DYNAMODB)
        assert ConditionExpression == "attribute_not_exists(pk)" and (Item["pk"], Item["sk"]) not in self.items
        self.items[(Item["pk"], Item["sk"])] = dict(Item)

    def verify(self, KeyId, Message, MessageType, Signature, SigningAlgorithm):  # noqa: N803
        """Record kms:Verify and check the fake signature."""
        self.record("kms:Verify", KeyId)
        return {"KeyId": KeyId, "SignatureValid": Signature == hashlib.sha256(KeyId.encode() + Message).digest()}


class StateTable:
    """The Console state table behind DynamoModelMap; records each call with its dynamodb:LeadingKeys."""

    def __init__(self, aws):
        self.aws, self.items = aws, {}

    def resource(self, service, config):
        """Return this fake for DynamoDB."""
        assert service == "dynamodb"
        return self

    def client(self, service):
        """Return this fake for DynamoDB."""
        assert service == "dynamodb"
        return self

    def Table(self, name):  # noqa: N802 - boto3 resource method name
        """Return this fake for the Console state table."""
        assert name == STATE_TABLE
        return self

    def record(self, action, pk, kms_action):
        """Record the table action on the partition and the ConsoleKey use."""
        self.aws.record(action, STACK_ARNS["ConsoleStateTable"], {"dynamodb:LeadingKeys": [pk]})
        self.aws.record(kms_action, STACK_KEYS["ConsoleKey"], VIA_DYNAMODB)  # the table's CMK (ConsoleKey)

    def get_item(self, Key, ConsistentRead):  # noqa: N803
        """Record the read and return the item."""
        self.record("dynamodb:GetItem", Key["pk"], "kms:Decrypt")
        item = self.items.get((Key["pk"], Key["sk"]))
        return {"Item": dict(item)} if item else {}

    def put_item(self, Item, ConditionExpression=None, **_):  # noqa: N803
        """Record the write and store the item, honouring attribute_not_exists."""
        self.record("dynamodb:PutItem", Item["pk"], "kms:GenerateDataKey")
        if ConditionExpression == "attribute_not_exists(pk)" and (Item["pk"], Item["sk"]) in self.items:
            from botocore.exceptions import ClientError

            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        self.items[(Item["pk"], Item["sk"])] = dict(Item)

    def query(self, KeyConditionExpression, **_):  # noqa: N803
        """Record the query and return the partition's items."""
        pk = KeyConditionExpression.get_expression()["values"][1]
        self.record("dynamodb:Query", pk, "kms:Decrypt")
        return {"Items": [dict(item) for (key, _sk), item in sorted(self.items.items()) if key == pk]}


def signed_kit(key):
    """A hook-up kit in a DSSE envelope signed with the fake KMS key."""
    from agentic_harness.shared.config.signed import EnvelopeSignature, SignedEnvelope, dsse_pae
    from agentic_harness_delivery.deployment.hookup_kit import KIT_PAYLOAD_TYPE, HookupKit

    kit = HookupKit(kit_id="kit-1", use_case_ref="use-case:probe", agent_ref="agent:probe", package_ref="pkg:probe@1",
                    package_digest="sha256:" + "b" * 64, signing_key_ref=key, control_bundle_ref="bundle:hub@1",
                    approved_bundle_version=1, control_bundle_digest="sha256:" + "c" * 64, release_seq=1,
                    stages=("dev",), artifacts=())
    payload = kit.model_dump_json().encode()
    signature = hashlib.sha256(key.encode() + hashlib.sha256(dsse_pae(KIT_PAYLOAD_TYPE, payload)).digest()).digest()
    return SignedEnvelope(payloadType=KIT_PAYLOAD_TYPE, payload=base64.b64encode(payload).decode(), signatures=(
        EnvelopeSignature(keyid=key, sig=base64.b64encode(signature).decode()),)).model_dump_json().encode()


def operator(subject):
    """A human operator principal."""
    from agentic_harness.shared.identity import PrincipalIdentity, PrincipalType
    from aigp_console_api.auth import ConsolePrincipal

    return ConsolePrincipal(identity=PrincipalIdentity(principal_type=PrincipalType.HUMAN, subject_key=subject,
                                                       identity_provider="cognito"),
                            actions=frozenset({"execute:prepare", "execute:approve", "execute:read"}),
                            scope_refs=frozenset({"application:probe"}))


def hosted_hookup_app(monkeypatch, stacks):
    """The real routes, wired only from the settings parameter CloudFormation renders from host.py's values."""
    import boto3
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from aigp_console_api.auth import resolve_principal
    from aigp_console_api.durable_routes import durable_router
    from aigp_console_api.hookup_routes import hookup_router
    from aigp_console_api.providers.aws.state import dynamo_console_state

    values = hosting.platform_from_outputs(hosting.environment_config("np"), stacks.get)
    statements, properties = render(values, ("ConsoleStateDeliveryManagedPolicy",), (STATE_ROLE_POLICY, HOOKUP_ROLE_POLICY))
    environ = hosted()
    apply_hosted_settings(environ, FakeSsm(properties["Value"]))
    for name in [name for name in SETTINGS if name.startswith("AIGP_HOOKUP_")]:
        monkeypatch.delenv(name, raising=False)
    for name, value in environ.items():
        if name.startswith("AIGP_HOOKUP_"):
            monkeypatch.setenv(name, value)
    aws = HookupAws()
    monkeypatch.setattr(boto3, "client", aws.client)
    monkeypatch.setattr(boto3, "resource", aws.resource)
    # The hosted state: DynamoModelMap over the state table, so every state write meets the role's LeadingKeys.
    state, actor = dynamo_console_state(table_name=STATE_TABLE, region_name=REGION, session=StateTable(aws)), {}
    app = FastAPI()
    app.include_router(hookup_router(state, lambda *args: None, window_hours=4))
    app.include_router(durable_router(state, lambda *args: None, window_hours=4))
    app.dependency_overrides[resolve_principal] = lambda: actor["value"]
    return TestClient(app), aws, actor, statements


def test_hosted_hookup_routes_prepare_approve_and_poll_with_exactly_the_granted_calls(monkeypatch):
    client, aws, actor, statements = hosted_hookup_app(monkeypatch, HOOKUP_STACKS)
    key = STACK_KEYS["ConsoleCandidateKey"]
    actor["value"] = operator("subject:operator-a")
    prepared = client.post("/v1/execute/hookups", json={
        "application_ref": "application:probe", "use_case_ref": "use-case:probe", "stage": "dev", "attempt_seq": 1,
        "kit_envelope": base64.b64encode(signed_kit(key)).decode(), "inputs": {"bundle": {"key": "b"}}})
    assert prepared.status_code == 201, prepared.text
    ref = prepared.json()["hookup_ref"]
    assert client.post(f"/v1/execute/hookups/{ref}/approve").status_code == 403  # the preparer may not approve
    actor["value"] = operator("subject:operator-b")
    approved = client.post(f"/v1/execute/hookups/{ref}/approve")
    assert approved.status_code == 200, approved.text
    execution = f"arn:aws:states:{REGION}:{ACCOUNT}:execution:HookupFlow-EXAMPLEflow1:{approved.json()['execution_name']}"
    assert approved.json()["execution_arn"] == execution
    polled = client.get(f"/v1/execute/hookups/{ref}")
    assert (polled.status_code, polled.json()["status"]) == (200, "RUNNING")
    listed = client.get("/v1/execute/durable/runs", params={"application_ref": "application:probe"})
    assert [item["hookup_ref"] for item in listed.json()] == [ref], listed.text
    assert {action for action, _, _ in aws.calls} == {
        "kms:Verify", "dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:Query", "kms:Decrypt", "kms:GenerateDataKey",
        "states:StartExecution", "states:DescribeExecution"}
    for action, resource, context in aws.calls:  # every call the routes made is granted, conditions included
        assert allowed(statements, action, resource, context), (action, resource, context)
    state_writes = {key for action, _, context in aws.calls if action == "dynamodb:PutItem"
                    for key in context.get("dynamodb:LeadingKeys", ())}
    assert state_writes == {"hookups"}  # the approval table has no pk/sk leading-key context here
    # Exactly this flow, table, keys and its executions; nothing else.
    other = HOOKUP_MACHINE.replace("HookupFlow-", "Other-")
    assert not allowed(statements, "states:StartExecution", other)
    assert not allowed(statements, "states:DescribeExecution", other.replace(":stateMachine:", ":execution:") + ":x")
    for action in ("states:StopExecution", "states:RedriveExecution"):  # the durable cancel and retry actions
        assert allowed(statements, action, execution)
    assert allowed(statements, "states:SendTaskSuccess", HOOKUP_MACHINE)  # reapprove resumes the parked task
    assert not allowed(statements, "dynamodb:PutItem", aws.table_arn().replace(HOOKUP_TABLE, "other"))
    assert not allowed(statements, "kms:Verify", STACK_KEYS["ControlBundleSigningKey"])
    assert not allowed(statements, "kms:Sign", key)
    hookup_only = render(hosting.platform_from_outputs(hosting.environment_config("np"), HOOKUP_STACKS.get), (),
                         (HOOKUP_ROLE_POLICY,))[0]
    assert not any(action.startswith("s3:") for item in hookup_only for action in as_list(item["Action"]))
    # The worker's documents (published-release, leases) stay out of the API role's reach.
    for key in ("worker-documents", "commands"):
        assert not allowed(hookup_only, "dynamodb:PutItem", STACK_ARNS["ConsoleStateTable"], {"dynamodb:LeadingKeys": [key]})
    assert not allowed(statements, "dynamodb:PutItem", STACK_ARNS["ConsoleStateTable"],
                       {"dynamodb:LeadingKeys": ["worker-documents"]})
    assert not allowed(statements, "dynamodb:PutItem", STACK_ARNS["ConsoleStateTable"],
                       {"dynamodb:LeadingKeys": ["hookups", "worker-documents"]})


def test_before_the_hookup_stack_exists_the_routes_stay_unconfigured_and_no_grant_is_made(monkeypatch):
    client, aws, actor, statements = hosted_hookup_app(monkeypatch, {"aigp-np-console": HOOKUP_STACKS["aigp-np-console"]})
    assert not [name for name in SETTINGS if name.startswith("AIGP_HOOKUP_") and name in os.environ]
    actor["value"] = operator("subject:operator-a")
    response = client.post("/v1/execute/hookups", json={
        "application_ref": "application:probe", "use_case_ref": "use-case:probe", "stage": "dev", "attempt_seq": 1,
        "kit_envelope": base64.b64encode(signed_kit(STACK_KEYS["ConsoleCandidateKey"])).decode(), "inputs": {}})
    assert response.status_code == 503 and aws.calls == []
    granted = {statement.get("Sid") for statement in statements}
    assert not granted & {"StartAndResumeHookups", "HookupAttempts", "VerifyHookupKits"}  # no flow: no grant


def test_pin_reaches_the_api_and_the_pause_forbids_read_the_configuration_through_it(monkeypatch):
    # np 2026-11-15: POST target-disabled answered 500 incomplete_reference; the API had no pin profile (DR24 A1).
    from types import SimpleNamespace

    from fastapi import HTTPException

    from apps.console.api.tests.test_platform_registration import S3, reference_and_content
    from aigp_console_api.policy_routes import pause_forbids_from_environment
    from aigp_console_api.providers.aws import platform_onboarding

    pin = {"GatewayAppConfigApplicationId": "gwapp", "GatewayHeadProfileId": "headprof",
           "GatewayApprovedConfigurationEnvironmentId": "pinenv", "GatewayApprovedConfigurationProfileId": "pinprof"}
    statements, properties = render(pin, policies=("ConsoleStateDeliveryManagedPolicy",))
    assert {"Sid": "ApprovedConfigurationPin", "Effect": "Allow",
            "Action": ["appconfig:StartConfigurationSession", "appconfig:GetLatestConfiguration"],
            "Resource": f"arn:aws:appconfig:{REGION}:{ACCOUNT}:application/gwapp/environment/pinenv/configuration/pinprof",
            } in statements
    assert "ApprovedConfigurationPin" not in {s.get("Sid") for s in render({}, ("ConsoleStateDeliveryManagedPolicy",))[0]}
    unpinned = json.loads(render({})[1]["Value"])
    assert not any(unpinned[f"AIGP_CONSOLE_ONBOARDING_CONFIGURATION_{f}"] for f in ("APPLICATION", "ENVIRONMENT", "PROFILE"))

    reference, content = reference_and_content()
    environ = hosted(AIGP_CONSOLE_MANIFEST_BUCKET="platform-artifacts")
    apply_hosted_settings(environ, FakeSsm(properties["Value"]))
    served = SimpleNamespace(bucket="platform-artifacts", key=reference["AIGP_CONSOLE_ONBOARDING_CONFIGURATION_KEY"],
                             version="exact-version", sha256=reference["AIGP_CONSOLE_ONBOARDING_CONFIGURATION_SHA256"])
    readers = []
    monkeypatch.setattr(platform_onboarding, "_pin_reader",
                        lambda *ids: readers.append(ids) or SimpleNamespace(current=lambda: served))
    monkeypatch.setattr(platform_onboarding, "_load", lambda ref: platform_onboarding._read(ref, S3(content)))
    forbids = pause_forbids_from_environment(SimpleNamespace(configured=lambda: True), environ)
    with pytest.raises(HTTPException) as refused:  # the configuration loaded; this fixture has no shared Gateway
        forbids._gateway()
    assert refused.value.status_code == 503 and readers == [("gwapp", "pinenv", "pinprof", REGION)]


def test_model_routes_invoke_exactly_the_two_task_functions_named_in_the_settings():
    # T10.12: host.py reads both task Lambdas from their stacks' outputs; console.yaml grants and settles exactly those.
    provisioning = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:aigp-np-provisioning-ProvisioningTaskFunction-A"
    hookup = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:aigp-np-hookup-TaskFunction-B"
    machine = f"arn:aws:states:{REGION}:{ACCOUNT}:stateMachine:ProvisioningFlow-C"
    stacks = {**HOOKUP_STACKS,
              "aigp-np-hookup": {"Outputs": [*(item for item in HOOKUP_STACKS["aigp-np-hookup"]["Outputs"]
                                               if item["OutputKey"] != "HookupTaskFunctionArn"),
                                             {"OutputKey": "HookupTaskFunctionArn", "OutputValue": hookup}]},
              "aigp-np-provisioning": {"Outputs": [{"OutputKey": "ProvisioningFlowArn", "OutputValue": machine},
                                                   {"OutputKey": "ProvisioningTaskFunctionArn",
                                                    "OutputValue": provisioning}]}}
    values = hosting.platform_from_outputs(hosting.environment_config("np"), stacks.get)
    statements, properties = render(values, ("ProvisioningFlowConsoleManagedPolicy",))
    (grant,) = [item for item in statements if "lambda:InvokeFunction" in as_list(item["Action"])]
    assert (grant["Sid"], grant["Action"], grant["Resource"]) == ("ModelRouteTasks", "lambda:InvokeFunction",
                                                                   [provisioning, hookup])
    environ = hosted()
    apply_hosted_settings(environ, FakeSsm(properties["Value"]))
    assert (environ["AIGP_PROVISIONING_TASK_FUNCTION"], environ["AIGP_HOOKUP_TASK_FUNCTION"]) == (provisioning, hookup)
    without = {**values, "HookupTaskFunctionArn": ""}  # one missing: no grant, and the routes answer 503
    assert not any("lambda:InvokeFunction" in as_list(item["Action"])
                   for item in render(without, ("ProvisioningFlowConsoleManagedPolicy",))[0])


def test_console_deploys_before_the_task_function_outputs_exist():
    # The task stacks roll only after Console up publishes their artifact: their missing outputs pass "" (no grant).
    stacks = {**HOOKUP_STACKS,
              "aigp-np-hookup": {"Outputs": [item for item in HOOKUP_STACKS["aigp-np-hookup"]["Outputs"]
                                             if item["OutputKey"] != "HookupTaskFunctionArn"]},
              "aigp-np-provisioning": {"Outputs": [{"OutputKey": "ProvisioningFlowArn", "OutputValue": "arn:flow"}]}}
    config = hosting.environment_config("np")
    values = hosting.platform_from_outputs(config, stacks.get)
    assert (values["ProvisioningTaskFunctionArn"], values["HookupTaskFunctionArn"]) == ("", "")
    assert not any("lambda:InvokeFunction" in as_list(item["Action"])
                   for item in render(values, ("ProvisioningFlowConsoleManagedPolicy",))[0])
    stacks["aigp-np-provisioning"] = {"Outputs": []}  # any other missing output still fails closed
    with pytest.raises(ValueError, match="ProvisioningStateMachineArn: stack aigp-np-provisioning has no output"):
        hosting.platform_from_outputs(config, stacks.get)


def test_console_reads_the_gateway_operator_flow_arn_once_its_stack_has_it():
    # T10.13: aigp-np-gateway-operator's GatewayOperatorFlowArn reaches the Console setting; before it exists, "".
    machine = f"arn:aws:states:{REGION}:{ACCOUNT}:stateMachine:aigp-np-gateway-operator"
    config = hosting.environment_config("np")
    stacks = {**HOOKUP_STACKS, "aigp-np-provisioning": {"Outputs": [
        {"OutputKey": key, "OutputValue": f"arn:aws:states:{REGION}:{ACCOUNT}:stateMachine:p"}
        for key in ("ProvisioningFlowArn", "ProvisioningTaskFunctionArn")]},
        "aigp-np-gateway-operator": {"Outputs": [{"OutputKey": "GatewayOperatorFlowArn", "OutputValue": machine}]}}
    assert hosting.platform_from_outputs(config, stacks.get)["GatewayOperatorStateMachineArn"] == machine
    stacks["aigp-np-gateway-operator"] = {"Outputs": []}
    assert hosting.platform_from_outputs(config, stacks.get)["GatewayOperatorStateMachineArn"] == ""
    assert "AIGP_GATEWAY_OPERATOR_STATE_MACHINE_ARN" in SETTINGS
