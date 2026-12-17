"""Closed bootstrap trust, policy, deadlines and exact final parameters."""
import importlib.util
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from agentic_harness_delivery.iam.manifest.compiler import _load_cloudformation


class CloudFormationLoader(yaml.SafeLoader):
    """Preserve intrinsic names so the tested stage branches are evaluated."""


def _construct_intrinsic(loader, suffix, node):
    if isinstance(node, yaml.ScalarNode):
        value = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node)
    else:
        value = loader.construct_mapping(node)
    return {suffix if suffix == "Ref" else f"Fn::{suffix}": value}


CloudFormationLoader.add_multi_constructor("!", _construct_intrinsic)


def load_yaml(value):
    return yaml.load(value, Loader=CloudFormationLoader)

ROOT = Path(__file__).resolve().parents[4]
SPEC = importlib.util.spec_from_file_location("shared_gateway_bootstrap", ROOT / "apps/console/infra/tools/shared_gateway_bootstrap.py")
bootstrap = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bootstrap)
_RENDER_SPEC = importlib.util.spec_from_file_location("shared_gateway_iam_render", ROOT / "apps/console/infra/tools/iam_render.py")
iam_render = importlib.util.module_from_spec(_RENDER_SPEC)
_RENDER_SPEC.loader.exec_module(iam_render)
NOW = datetime(2026, 10, 25, 12, tzinfo=UTC)
ACCOUNT, REGION = "123456789012", "us-west-2"


def parameters():
    receipt = {"schema_version": "aigp.gateway-bootstrap.v1", "account_id": ACCOUNT, "region": REGION,
        "gateway_name": "aigp-shared-gateway", "policy_engine_arn": f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:policy-engine/aigp_shared_routes-ab123",
        "source_revision": "a"*40, "observed_at": "2026-10-25T12:00:00Z", "expires_at": "2026-10-25T12:10:00Z",
        "target_count": 0, "permit_policy_count": 0, "approved_configuration_present": False,
        "bootstrap_client_id": "unissuedreservedbootstrap", "existing_client_ids": ["production", "validation"],
        "evidence_refs": ["evidence:native-targets-empty", "evidence:native-permits-empty", "evidence:no-approved-config"]}
    common = {"GatewayName": receipt["gateway_name"],
        "PlatformEncryptionKeyArn": f"arn:aws:kms:{REGION}:{ACCOUNT}:key/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        "BootstrapReceiptDigest": bootstrap.digest(receipt)}
    role = {**common, "Stage": "bootstrap", "PolicyEngineArn": receipt["policy_engine_arn"], "ExactGatewayArn": "",
        "BootstrapExpiresAt": receipt["expires_at"], "RequestInterceptorLambdaArn": "", "ResponseInterceptorLambdaArn": ""}
    gateway = {**common, "EnableGateway": "true", "GatewayStage": "bootstrap", "BootstrapClientId": receipt["bootstrap_client_id"],
        "PinnedGatewayArn": "", "GatewayExecutionRoleArn": f"arn:aws:iam::{ACCOUNT}:role/aigp-dedicated-gateway",
        "RequestInterceptorLambdaArn": "", "ResponseInterceptorLambdaArn": ""}
    return role, gateway, receipt


def test_closed_bootstrap_then_exact_pin_then_qualified_final():
    role, gateway, receipt = parameters()
    value = bootstrap.validate(role, gateway, receipt, now=NOW)
    assert value["gateway_trust"].endswith("gateway/aigp-shared-gateway-*")
    assert not value["native_acceptance"] and not value["cloud_mutations"]
    role.update(Stage="pinned", ExactGatewayArn=f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:gateway/aigp-shared-gateway-ab123")
    assert bootstrap.validate(role, gateway, receipt, now=NOW)["gateway_trust"] == role["ExactGatewayArn"]
    role["Stage"] = "final"
    gateway.update(GatewayStage="final", PinnedGatewayArn=role["ExactGatewayArn"], BootstrapClientId="")
    for field, suffix in (("RequestInterceptorLambdaArn", "request"), ("ResponseInterceptorLambdaArn", "response")):
        role[field] = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:aigp-{suffix}"  # DR35: role grants <function>:*
        gateway[field] = role[field] + ":live"  # T1.4: the Gateway names the alias, set once
    assert bootstrap.validate(role, gateway, receipt, now=NOW)["stage"] == "final"


@pytest.mark.parametrize("arn", ["other-request:live",  # an alias outside the role's <function>:* grant
                                 "aigp-request:7"])     # a numeric version: every code roll would repin the Gateway
def test_final_refuses_an_interceptor_that_is_not_an_alias_the_role_grants(arn):
    role, gateway, receipt = transition_parameters("final")
    gateway["RequestInterceptorLambdaArn"] = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{arn}"
    with pytest.raises(ValueError, match="alias of the function the role grants"):
        bootstrap.validate(role, gateway, receipt, now=NOW)


@pytest.mark.parametrize("field,value", [("target_count", 1), ("target_count", False), ("permit_policy_count", 1),
    ("approved_configuration_present", True), ("bootstrap_client_id", "validation"), ("existing_client_ids", []),
    ("expires_at", "2026-10-25T12:16:00Z"), ("observed_at", "2026-10-25T11:54:00Z"), ("evidence_refs", [])])
def test_receipt_cannot_authorize_effects_or_reuse_existing_client_or_stale_time(field, value):
    role, gateway, receipt = parameters()
    receipt[field] = value
    role["BootstrapReceiptDigest"] = gateway["BootstrapReceiptDigest"] = bootstrap.digest(receipt)
    if field == "expires_at":
        role["BootstrapExpiresAt"] = value
    if field == "bootstrap_client_id":
        gateway["BootstrapClientId"] = value
    with pytest.raises(ValueError):
        bootstrap.validate(role, gateway, receipt, now=NOW)


@pytest.mark.parametrize("target,field,value", [("role", "BootstrapReceiptDigest", "sha256:"+"b"*64),
    ("gateway", "ApprovedClientIds", "production"), ("gateway", "RequestInterceptorLambdaArn", "arn:unsafe"),
    ("role", "PolicyEngineArn", "arn:aws:bedrock-agentcore:us-east-1:999999999999:policy-engine/foreign"),
    ("gateway", "GatewayExecutionRoleArn", "arn:aws:iam::999999999999:role/foreign"),
    ("role", "PlatformEncryptionKeyArn", "arn:aws:kms:us-east-1:999999999999:key/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")])
def test_closed_parameter_pairs_reject_foreign_or_effectful_bootstrap(target, field, value):
    role, gateway, receipt = parameters()
    (role if target == "role" else gateway)[field] = value
    with pytest.raises(ValueError):
        bootstrap.validate(role, gateway, receipt, now=NOW)


def test_native_pin_and_final_never_accept_wildcards_foreign_arn_or_lambda_alias():
    role, gateway, receipt = parameters()
    role.update(Stage="pinned", ExactGatewayArn=f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:gateway/aigp-shared-gateway-ab123")
    for arn in (role["ExactGatewayArn"]+"*", role["ExactGatewayArn"].replace(ACCOUNT, "999999999999"),
                role["ExactGatewayArn"].replace("aigp-shared-gateway", "foreign")):
        changed = {**role, "ExactGatewayArn": arn}
        with pytest.raises(ValueError):
            bootstrap.validate(changed, gateway, receipt, now=NOW)
    role["Stage"] = "final"
    gateway.update(GatewayStage="final", PinnedGatewayArn=role["ExactGatewayArn"], BootstrapClientId="")
    for field in ("RequestInterceptorLambdaArn", "ResponseInterceptorLambdaArn"):
        role[field] = gateway[field] = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:aigp-interceptor:live"
    with pytest.raises(ValueError):
        bootstrap.validate(role, gateway, receipt, now=NOW)


@pytest.mark.parametrize("stage", ["pinned", "final"])
@pytest.mark.parametrize("field,value", [
    ("target_count", 1), ("permit_policy_count", 1),
    ("bootstrap_client_id", "production"), ("evidence_refs", []),
])
def test_later_stages_preserve_closed_receipt_lineage(stage, field, value):
    role, gateway, receipt = parameters()
    role.update(Stage=stage, ExactGatewayArn=f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:gateway/aigp-shared-gateway-ab123")
    receipt[field] = value
    role["BootstrapReceiptDigest"] = gateway["BootstrapReceiptDigest"] = bootstrap.digest(receipt)
    with pytest.raises(ValueError):
        bootstrap.validate(role, gateway, receipt, now=NOW)


@pytest.mark.parametrize("field,value", [
    ("ApprovedClientIds", "production"), ("BootstrapClientId", "validation"),
    ("PinnedGatewayArn", "arn:unexpected"), ("RequestInterceptorLambdaArn", "arn:effect"),
])
def test_exact_pin_retains_unusable_foundation(field, value):
    role, gateway, receipt = parameters()
    role.update(Stage="pinned", ExactGatewayArn=f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:gateway/aigp-shared-gateway-ab123")
    gateway[field] = value
    with pytest.raises(ValueError):
        bootstrap.validate(role, gateway, receipt, now=NOW)


def test_expired_receipt_is_only_historical_after_exact_pin():
    role, gateway, receipt = parameters()
    later = datetime(2026, 10, 25, 13, tzinfo=UTC)
    with pytest.raises(ValueError):
        bootstrap.validate(role, gateway, receipt, now=later)
    role.update(Stage="pinned", ExactGatewayArn=f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:gateway/aigp-shared-gateway-ab123")
    assert bootstrap.validate(role, gateway, receipt, now=later)["stage"] == "pinned"


def resolve(value, params, conditions):
    if isinstance(value, list):
        return [resolve(item, params, conditions) for item in value]
    if not isinstance(value, dict):
        return value
    if set(value) == {"Ref"}:
        return params.get(value["Ref"], value["Ref"])
    if set(value) == {"Fn::Equals"}:
        left, right = resolve(value["Fn::Equals"], params, conditions)
        return left == right
    if set(value) == {"Fn::Not"}:
        return not resolve(value["Fn::Not"][0], params, conditions)
    if set(value) == {"Fn::Split"}:
        delimiter, selected = resolve(value["Fn::Split"], params, conditions)
        return selected.split(delimiter)
    if set(value) == {"Fn::Select"}:
        index, selected = resolve(value["Fn::Select"], params, conditions)
        return selected[int(index)]
    if set(value) == {"Fn::Sub"} and isinstance(value["Fn::Sub"], str):  # ${Name} only; unknown names stay
        return re.sub(r"\$\{([^}]+)\}", lambda found: str(params.get(found[1], found[0])), value["Fn::Sub"])
    if set(value) == {"Fn::If"}:
        cond, yes, no = value["Fn::If"]
        return resolve(yes if conditions[cond] else no, params, conditions)
    return {key: resolve(item, params, conditions) for key, item in value.items()}


def test_resolved_template_stages_cannot_grant_effects_before_exact_pin_and_final():
    # The role's policies are rendered from IAM catalog grants (#645): test the template as host.py plans it.
    template = iam_render.rendered(ROOT / "apps/console/infra/templates/shared-gateway-execution-role.yaml", load=_load_cloudformation)
    role, gateway, receipt = parameters()
    for stage in ("bootstrap", "pinned", "final"):
        exact = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:gateway/aigp-shared-gateway-observed"
        values = {**role, "Stage": stage, "ExactGatewayArn": exact, "AWS::AccountId": ACCOUNT,
                  "RuntimeTargetCredentialProviderArn": ""}  # the Default: the rules keep it empty before final
        conditions = {key: resolve(expr, values, {}) for key, expr in template["Conditions"].items()}
        rendered = resolve(template["Resources"]["GatewayExecutionRole"]["Properties"], values, conditions)
        trust = rendered["AssumeRolePolicyDocument"]["Statement"][0]["Condition"]
        statements = rendered["Policies"][0]["PolicyDocument"]["Statement"]
        allows = [statement for statement in statements if isinstance(statement, dict) and statement.get("Effect") == "Allow"]
        assert trust["StringEquals"]["aws:SourceAccount"] == ACCOUNT
        if stage == "bootstrap":
            assert "DateLessThan" in trust and "ArnLike" in trust
            assert {action for statement in allows for action in statement["Action"]} == {
                "bedrock-agentcore:GetPolicyEngine", "bedrock-agentcore:AuthorizeAction", "bedrock-agentcore:PartiallyAuthorizeActions",
                "kms:Decrypt", "kms:GenerateDataKey", "kms:CreateGrant", "kms:DescribeKey"}
        else:
            assert trust["ArnEquals"]["aws:SourceArn"] == exact and "ArnLike" not in trust
            assert "DateLessThan" not in trust
            crypto = next(statement for statement in allows if statement["Sid"] == "ExactGatewayEncryptionContext")
            assert crypto["Condition"]["StringEquals"]["kms:EncryptionContext:aws:bedrock-agentcore-gateway:arn"] == exact
            native_crypto = next(statement for statement in allows if statement["Sid"] == "ExactObservedGatewayEncryptionContext")
            assert native_crypto["Action"] == ["kms:Decrypt", "kms:GenerateDataKey"]
            assert native_crypto["Resource"] == values["PlatformEncryptionKeyArn"]
            assert native_crypto["Condition"]["StringEquals"] == {
                "aws:PrincipalAccount": ACCOUNT, "kms:EncryptionContext:accountId": ACCOUNT,
                "kms:EncryptionContext:gatewayId": "aigp-shared-gateway-observed",
            }
        assert any("lambda:InvokeFunction" in statement["Action"] for statement in allows) == (stage == "final")
        engine_read = next(statement for statement in allows if statement["Sid"] == "ReadExactPolicyEngineEncryptionContext")
        assert engine_read["Action"] == ["kms:Decrypt"]
        assert engine_read["Resource"] == values["PlatformEncryptionKeyArn"]
        assert engine_read["Condition"]["StringEquals"] == {
            "kms:EncryptionContext:aws:bedrock-agentcore-policy:policy-engine-arn": values["PolicyEngineArn"],
        }
        if stage == "bootstrap":
            for statement in allows:
                if statement["Sid"].startswith("Bootstrap"):
                    assert statement["Resource"] == values["PlatformEncryptionKeyArn"]
                    assert statement["Condition"]["DateLessThan"]["aws:CurrentTime"] == values["BootstrapExpiresAt"]
            assert not any("kms:Encrypt" in statement["Action"] for statement in allows)
        else:
            assert not any(statement["Sid"].startswith("Bootstrap") for statement in allows)
    foundation = load_yaml((ROOT / "apps/console/infra/templates/shared-services.yaml").read_text())
    assert not any(resource["Type"] in {"AWS::BedrockAgentCore::GatewayTarget", "AWS::BedrockAgentCore::Policy"} for resource in foundation["Resources"].values())
    # The mode is a parameter (the AIGP demo Gateway runs the profile's LOG_ONLY); the default stays ENFORCE.
    assert foundation["Resources"]["Gateway"]["Properties"]["PolicyEngineConfiguration"]["Mode"] == {"Ref": "PolicyEngineMode"}
    assert foundation["Parameters"]["PolicyEngineMode"]["Default"] == "ENFORCE"
    for stage in ("bootstrap", "final"):
        values = {**gateway, "GatewayStage": stage}
        conditions = {key: resolve(expr, values, {}) for key, expr in foundation["Conditions"].items()}
        rendered = resolve(foundation["Resources"]["Gateway"]["Properties"], values, conditions)
        assert rendered["KmsKeyArn"] == values["PlatformEncryptionKeyArn"]
        if stage == "bootstrap":
            assert rendered["InterceptorConfigurations"] == "AWS::NoValue"
            assert rendered["AuthorizerConfiguration"]["CustomJWTAuthorizer"]["AllowedClients"] == [receipt["bootstrap_client_id"]]
        else:
            assert len(rendered["InterceptorConfigurations"]) == 2
            # T10.9: no client list. resolve() keeps AWS::NoValue as a marker, which CloudFormation drops.
            assert rendered["AuthorizerConfiguration"]["CustomJWTAuthorizer"].get("AllowedClients", "AWS::NoValue") == "AWS::NoValue"


def transition_parameters(stage):
    role, gateway, receipt = parameters()
    role.update(Stage=stage, ExactGatewayArn=f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:gateway/aigp-shared-gateway-ab123")
    if stage == "final":
        gateway.update(GatewayStage="final", PinnedGatewayArn=role["ExactGatewayArn"],
                       BootstrapClientId="")
        for field, suffix in (("RequestInterceptorLambdaArn", "request"), ("ResponseInterceptorLambdaArn", "response")):
            role[field] = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:aigp-{suffix}"
            gateway[field] = role[field] + ":live"
    return role, gateway, receipt


@pytest.mark.parametrize("stage", ["pinned", "final"])
@pytest.mark.parametrize("tamper", [
    "deadline", "account", "foreign_key", "different_key", "gateway_arn", "existing_bootstrap_client",
    "receipt_targets", "receipt_permits", "receipt_config", "digest", "invocation",
])
def test_every_closed_transition_fence_holds_for_pinned_and_final(stage, tamper):
    role, gateway, receipt = transition_parameters(stage)
    if tamper == "deadline":
        role["BootstrapExpiresAt"] = "2026-10-25T13:00:00Z"
    elif tamper == "account":
        gateway["GatewayExecutionRoleArn"] = gateway["GatewayExecutionRoleArn"].replace(ACCOUNT, "999999999999")
    elif tamper == "foreign_key":
        role["PlatformEncryptionKeyArn"] = role["PlatformEncryptionKeyArn"].replace(ACCOUNT, "999999999999")
    elif tamper == "different_key":
        gateway["PlatformEncryptionKeyArn"] = gateway["PlatformEncryptionKeyArn"].replace("aaaaaaaa", "bbbbbbbb")
    elif tamper == "gateway_arn":
        role["ExactGatewayArn"] += "-sibling*"
    elif tamper == "existing_bootstrap_client":
        receipt["existing_client_ids"].append(receipt["bootstrap_client_id"])
    elif tamper == "receipt_targets":
        receipt["target_count"] = 1
    elif tamper == "receipt_permits":
        receipt["permit_policy_count"] = 1
    elif tamper == "receipt_config":
        receipt["approved_configuration_present"] = True
    elif tamper == "digest":
        role["BootstrapReceiptDigest"] = "sha256:" + "0" * 64
    elif stage == "pinned":
        role["RequestInterceptorLambdaArn"] = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:aigp-request:1"
    else:
        role["RequestInterceptorLambdaArn"] = gateway["RequestInterceptorLambdaArn"] = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:aigp-request:latest"
    if tamper.startswith("receipt_") or tamper == "existing_bootstrap_client":
        role["BootstrapReceiptDigest"] = gateway["BootstrapReceiptDigest"] = bootstrap.digest(receipt)
    with pytest.raises(ValueError):
        bootstrap.validate(role, gateway, receipt, now=NOW)


def test_rotated_engine_validates_only_when_the_rotation_ends_at_the_receipt_engine():
    # np 15 Nov: the Gateway moved to a new policy engine; the receipt records the reviewed rotation.
    role, gateway, receipt = transition_parameters("final")
    old, new = receipt["policy_engine_arn"], receipt["policy_engine_arn"].replace("ab123", "cd456")
    receipt.update(policy_engine_arn=new,
                   policy_engine_rotations=[{"from": old, "to": new, "rotated_at": "2026-11-15T06:10:00Z"}])
    role["PolicyEngineArn"] = new
    role["BootstrapReceiptDigest"] = gateway["BootstrapReceiptDigest"] = bootstrap.digest(receipt)
    bootstrap.validate(role, gateway, receipt, now=NOW)
    receipt["policy_engine_rotations"][-1]["to"] = old
    role["BootstrapReceiptDigest"] = gateway["BootstrapReceiptDigest"] = bootstrap.digest(receipt)
    with pytest.raises(ValueError, match="rotations"):
        bootstrap.validate(role, gateway, receipt, now=NOW)
