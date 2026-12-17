"""Reviewed native authority yields exact table/key pairs and no signer writes."""
import copy
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from aigp_console_api.providers.aws.native_permissions import NativePermission

ROOT = Path(__file__).resolve().parents[4]
SPEC = importlib.util.spec_from_file_location(
    "native_permission_host", ROOT / "apps/console/infra/tools/host.py",
)
hosting = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(hosting)
ACCOUNT, REGION = "123456789012", "us-west-2"


def template():
    return {"Resources": {
        role: {"Properties": {"Policies": []}}
        for role in ("ConsoleApiRole", "ConsoleWorkerRole")
    }}


def configuration():
    return SimpleNamespace(
        consumer_projection_bindings=tuple(
            SimpleNamespace(
                table_arn=f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/feed-{name}",
                partition_value=f"APPLICATION#{name}",
            ) for name in ("one", "two")
        ),
        application_adapters=(SimpleNamespace(
            account_id=ACCOUNT, region=REGION,
            source=SimpleNamespace(signers=(SimpleNamespace(
                key_arn=f"arn:aws:kms:{REGION}:{ACCOUNT}:key/approved-signer",
            ),)),
            native_permissions=(NativePermission(
                permission_ref="permission:state",
                actions=("dynamodb:PutItem", "dynamodb:Query"),
                resource_arns=(f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/native-state",),
                dynamodb_isolation="exact-partitions", leading_key_prefixes=("APPLICATION#one#",),
            ),),
        ),),
    )


def statements(value, role):
    return value["Resources"][role]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]


def test_directory_verifier_preflight_denies_partial_foreign_and_mutable_invocation_authority():
    good = {
        "NativeReadVerifierFunctionArn": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:owned-read-verifier:7",
        "NativeReadInventoryDigest": "sha256:" + "a" * 64,
    }
    hosting.validate_native_read_verifier({}, account=ACCOUNT, region=REGION)
    hosting.validate_native_read_verifier(good, account=ACCOUNT, region=REGION)
    for changes in (
        {"NativeReadInventoryDigest": ""},
        {"NativeReadVerifierFunctionArn": ""},
        {"NativeReadVerifierFunctionArn": good["NativeReadVerifierFunctionArn"].replace(ACCOUNT, "999999999999")},
        {"NativeReadVerifierFunctionArn": good["NativeReadVerifierFunctionArn"].replace(REGION, "us-east-1")},
        {"NativeReadVerifierFunctionArn": good["NativeReadVerifierFunctionArn"].rsplit(":", 1)[0]},
        {"NativeReadVerifierFunctionArn": good["NativeReadVerifierFunctionArn"].rsplit(":", 1)[0] + ":live"},
        {"NativeReadInventoryDigest": "a" * 64},
    ):
        with pytest.raises(ValueError, match="paired immutable"):
            hosting.validate_native_read_verifier({**good, **changes}, account=ACCOUNT, region=REGION)


def test_feed_tables_keep_exact_partition_pairing_and_api_cannot_mutate_or_sign():
    value = template()
    hosting.synthesize_native_platform_permissions(
        value, configuration(), account=ACCOUNT, region=REGION,
    )
    api = statements(value, "ConsoleApiRole")
    feeds = [s for s in api if s["Action"] == ["dynamodb:Query"]]
    assert len(feeds) == 2
    for name in ("one", "two"):
        assert {
            "Effect": "Allow", "Action": ["dynamodb:Query"],
            "Resource": f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/feed-{name}",
            "Condition": {"ForAllValues:StringEquals": {
                "dynamodb:LeadingKeys": [f"APPLICATION#{name}"],
            }},
        } in feeds
    assert {a for s in api for a in s["Action"]} == {
        "dynamodb:Query", "kms:DescribeKey", "kms:Verify",
    }
    worker = statements(value, "ConsoleWorkerRole")
    owned = next(s for s in worker if "dynamodb:PutItem" in s["Action"])
    assert owned["Condition"] == {
        "ForAllValues:StringLike": {"dynamodb:LeadingKeys": ["APPLICATION#one#*"]},
        "Null": {"dynamodb:LeadingKeys": "false"},
    }
    assert all("kms:Sign" not in s["Action"] and "dynamodb:Scan" not in s["Action"]
               for s in (*api, *worker))


def test_consumer_writes_cannot_forge_producer_rpc_aliases():
    from fnmatch import fnmatchcase

    approved = configuration()
    arn = f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/consumer-correlation"
    approved.application_adapters[0].native_permissions = (
        NativePermission(
            permission_ref="permission:consumer-marker",
            actions=("dynamodb:PutItem", "dynamodb:UpdateItem"),
            resource_arns=(arn,), dynamodb_isolation="exact-partitions",
            leading_key_prefixes=("acceptance:",),
        ),
        NativePermission(
            permission_ref="permission:consumer-read",
            actions=("dynamodb:GetItem",), resource_arns=(arn,),
            dynamodb_isolation="dedicated-table",
            ownership_receipt_ref="receipt:dedicated-consumer-table",
        ),
    )
    value = template()
    hosting.synthesize_native_platform_permissions(
        value, approved, account=ACCOUNT, region=REGION,
    )
    worker = statements(value, "ConsoleWorkerRole")
    writer = next(s for s in worker if "dynamodb:PutItem" in s["Action"])
    condition = writer["Condition"]

    def allowed(keys):
        patterns = condition["ForAllValues:StringLike"]["dynamodb:LeadingKeys"]
        return keys is not None and all(
            any(fnmatchcase(key, pattern) for pattern in patterns) for key in keys
        )

    assert condition["Null"] == {"dynamodb:LeadingKeys": "false"}
    assert allowed(["acceptance:approved"])
    assert not allowed(None)
    assert not allowed(["client-rpc:producer-owned"])
    assert not allowed(["acceptance:approved", "client-rpc:producer-owned"])
    reader = next(s for s in worker if s["Action"] == ["dynamodb:GetItem"])
    assert reader["Resource"] == [arn] and "Condition" not in reader
    assert all(arn not in s["Resource"] for s in statements(value, "ConsoleApiRole"))


def test_exact_native_key_permissions_reject_absent_context():
    approved = configuration()
    approved.application_adapters[0].native_permissions = (
        NativePermission(
            permission_ref="permission:one-partition", actions=("dynamodb:PutItem",),
            resource_arns=(f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/one",),
            dynamodb_isolation="exact-partitions", leading_keys=("APPLICATION#one",),
        ),
    )
    value = template()
    hosting.synthesize_native_platform_permissions(value, approved, account=ACCOUNT, region=REGION)
    writer = next(s for s in statements(value, "ConsoleWorkerRole") if "dynamodb:PutItem" in s["Action"])
    assert writer["Condition"] == {
        "ForAllValues:StringEquals": {"dynamodb:LeadingKeys": ["APPLICATION#one"]},
        "Null": {"dynamodb:LeadingKeys": "false"},
    }


def test_coordination_owner_reads_are_exact_and_do_not_copy_worker_credentials():
    approved = configuration()
    signer = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/independent-owner"
    pool = f"arn:aws:cognito-idp:{REGION}:{ACCOUNT}:userpool/{REGION}_approved"
    table = f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/legacy-obligations"
    verifier = f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:owned-read-verifier:7"
    approved.application_adapters[0].coordination_read_verifier = SimpleNamespace(function_arn=verifier)
    approved.application_adapters[0].coordination_policies = (
        SimpleNamespace(
            owner_signers=(SimpleNamespace(key_arn=signer),),
            read_pins=(
                SimpleNamespace(kind="cognito-client", resource_arn=pool),
                SimpleNamespace(
                    kind="dynamodb-item", resource_arn=table,
                    item_key={"pk": "original-request", "sk": "settlement"},
                    partition_key_name="pk",
                ),
            ),
        ),
    )
    value = template()
    hosting.synthesize_native_platform_permissions(
        value, approved, account=ACCOUNT, region=REGION,
    )
    api = statements(value, "ConsoleApiRole")
    assert {
        "Effect": "Allow", "Action": ["lambda:InvokeFunction"],
        "Resource": [verifier],
    } in api
    assert {
        "Effect": "Allow", "Action": ["dynamodb:GetItem"], "Resource": [table],
        "Condition": {
            "ForAllValues:StringEquals": {"dynamodb:LeadingKeys": ["original-request"]},
            "Null": {"dynamodb:LeadingKeys": "false"},
        },
    } in api
    assert all(
        not (set(row["Action"]) & {"kms:Sign", "dynamodb:PutItem",
                                  "dynamodb:UpdateItem", "secretsmanager:GetSecretValue",
                                  "cognito-idp:DescribeUserPoolClient"})
        for row in api
    )
    assert not any(table in row["Resource"]
                   for row in statements(value, "ConsoleWorkerRole"))
    assert any(signer in row["Resource"] for row in api if row["Action"] == ["kms:DescribeKey", "kms:Verify"])


def test_api_identity_reads_without_fixed_verifier_fail_closed():
    approved = configuration()
    approved.application_adapters[0].maintenance_policies = (
        SimpleNamespace(owner_signers=(), read_pins=(SimpleNamespace(
            kind="cognito-client",
            resource_arn=f"arn:aws:cognito-idp:{REGION}:{ACCOUNT}:userpool/{REGION}_approved",
        ),)),
    )
    value = template()
    with pytest.raises(ValueError, match="exact qualified verifier"):
        hosting.synthesize_native_platform_permissions(value, approved, account=ACCOUNT, region=REGION)
    assert all(not resource["Properties"]["Policies"]
               for resource in value["Resources"].values())


def test_foreign_coordination_pin_fails_before_mutating_either_role():
    approved = configuration()
    approved.application_adapters[0].coordination_policies = (
        SimpleNamespace(
            owner_signers=(),
            read_pins=(SimpleNamespace(
                kind="lambda",
                resource_arn="arn:aws:lambda:us-east-1:999999999999:function:foreign",
            ),),
        ),
    )
    value = template()
    with pytest.raises(ValueError, match="approved account and Region"):
        hosting.synthesize_native_platform_permissions(
            value, approved, account=ACCOUNT, region=REGION,
        )
    assert all(not resource["Properties"]["Policies"]
               for resource in value["Resources"].values())


def test_foreign_target_or_signer_fails_before_policy_mutation():
    for change in ("target", "signer", "feed"):
        approved = configuration()
        if change == "target":
            approved.application_adapters[0].account_id = "999999999999"
        elif change == "signer":
            approved.application_adapters[0].source.signers[0].key_arn = (
                "arn:aws:kms:us-east-1:999999999999:key/foreign"
            )
        else:
            approved.consumer_projection_bindings[0].table_arn = (
                "arn:aws:dynamodb:us-east-1:999999999999:table/foreign"
            )
        value = template()
        with pytest.raises(ValueError):
            hosting.synthesize_native_platform_permissions(
                value, approved, account=ACCOUNT, region=REGION,
            )
        assert all(not resource["Properties"]["Policies"]
                   for resource in value["Resources"].values())


def test_api_planner_can_check_exact_gateway_ownership_without_effect_execution():
    approved = configuration()
    gateway = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:gateway/approved-gateway"
    secret = f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:worker-credential"
    approved.application_adapters[0].native_permissions += (
        NativePermission(
            permission_ref="permission:gateway-owner",
            actions=("bedrock-agentcore:GetGateway", "bedrock-agentcore:ListTagsForResource"),
            resource_arns=(gateway,),
        ),
        NativePermission(
            permission_ref="permission:worker-credential",
            actions=("secretsmanager:GetSecretValue",), resource_arns=(secret,),
        ),
    )
    value = template()
    hosting.synthesize_native_platform_permissions(
        value, approved, account=ACCOUNT, region=REGION,
    )
    api = statements(value, "ConsoleApiRole")
    assert {
        "Effect": "Allow",
        "Action": ["bedrock-agentcore:GetGateway", "bedrock-agentcore:ListTagsForResource"],
        "Resource": [gateway],
    } in api
    assert all("secretsmanager:GetSecretValue" not in s["Action"] for s in api)
    assert all(secret not in s["Resource"] for s in api)
    worker = statements(value, "ConsoleWorkerRole")
    assert any(s["Resource"] == [secret] for s in worker)
    assert all("bedrock-agentcore:InvokeGateway" not in s["Action"] for s in (*api, *worker))


def test_synthesis_cannot_overwrite_or_duplicate_an_existing_authority_policy():
    value = template()
    value["Resources"]["ConsoleWorkerRole"]["Properties"]["Policies"].append({
        "PolicyName": "ApprovedNativeApplicationPorts",
        "PolicyDocument": {"Version": "2012-10-17", "Statement": []},
    })
    with pytest.raises(ValueError, match="overwrite"):
        hosting.synthesize_native_platform_permissions(
            value, configuration(), account=ACCOUNT, region=REGION,
        )


def test_actual_console_template_preserves_conditional_policies_and_exact_native_authority():
    value = hosting.load_planned_template()  # synthesis runs after the catalog render, as in plan()
    original = copy.deepcopy(value)
    assert any("Fn::If" in policy for policy in value["Resources"]["ConsoleApiRole"]["Properties"]["Policies"])
    hosting.synthesize_native_platform_permissions(
        value, configuration(), account=ACCOUNT, region=REGION,
    )
    for role in ("ConsoleApiRole", "ConsoleWorkerRole"):
        before = original["Resources"][role]["Properties"]["Policies"]
        after = value["Resources"][role]["Properties"]["Policies"]
        assert after[:-1] == before
        assert hosting.canonical(after[:-1]) == hosting.canonical(before)
        assert after[-1]["PolicyName"] == "ApprovedNativeApplicationPorts"
        approved = after[-1]["PolicyDocument"]["Statement"]
        for name in ("one", "two"):
            assert {
                "Effect": "Allow", "Action": ["dynamodb:Query"],
                "Resource": f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/feed-{name}",
                "Condition": {"ForAllValues:StringEquals": {
                    "dynamodb:LeadingKeys": [f"APPLICATION#{name}"],
                }},
            } in approved
        actions = {action for statement in approved for action in statement["Action"]}
        assert "kms:Verify" in actions and "kms:Sign" not in actions and "dynamodb:Scan" not in actions
        assert ("dynamodb:PutItem" in actions) == (role == "ConsoleWorkerRole")


@pytest.mark.parametrize("branch", [1, 2])
def test_conditional_authority_in_either_branch_rejects_before_any_role_changes(branch):
    value = template()
    alternatives = [
        {"PolicyName": "ordinary", "PolicyDocument": {"Statement": []}},
        {"Ref": "AWS::NoValue"},
    ]
    alternatives[branch - 1] = {
        "Fn::If": ["Nested", {
            "PolicyName": "ApprovedNativeApplicationPorts",
            "PolicyDocument": {"Statement": []},
        }, {"Ref": "AWS::NoValue"}],
    }
    value["Resources"]["ConsoleWorkerRole"]["Properties"]["Policies"] = [
        {"Fn::If": ["Enabled", *alternatives]},
    ]
    before = copy.deepcopy(value)
    with pytest.raises(ValueError, match="overwrite"):
        hosting.synthesize_native_platform_permissions(
            value, configuration(), account=ACCOUNT, region=REGION,
        )
    assert value == before


@pytest.mark.parametrize("policy", [
    {"Fn::If": ["Enabled", {"Ref": "AWS::NoValue"}]},
    {"Fn::If": ["", {"Ref": "AWS::NoValue"}, {"Ref": "AWS::NoValue"}]},
    {"Fn::If": ["Enabled", {"Ref": "AWS::NoValue"}, None]},
    {"Fn::If": ["Enabled", {"Ref": "AWS::NoValue"}, {"Ref": "Unexpected"}]},
    {"Fn::If": ["Enabled", {"Ref": "AWS::NoValue"}, {"Ref": "AWS::NoValue"}], "PolicyName": "other"},
])
def test_malformed_conditional_policy_fails_clearly_without_partial_authority(policy):
    value = template()
    value["Resources"]["ConsoleWorkerRole"]["Properties"]["Policies"] = [policy]
    before = copy.deepcopy(value)
    with pytest.raises(ValueError, match="Native application IAM requires"):
        hosting.synthesize_native_platform_permissions(
            value, configuration(), account=ACCOUNT, region=REGION,
        )
    assert value == before
