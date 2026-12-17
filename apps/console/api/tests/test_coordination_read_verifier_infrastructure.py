"""Concrete permission fences for the isolated credential-bearing metadata read."""

import re
from copy import deepcopy
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[4]
TEMPLATE = ROOT / "apps/console/infra/templates/coordination-read-verifier.yaml"
ACCOUNT, REGION = "123456789012", "us-west-2"


class Loader(yaml.SafeLoader):
    pass


def intrinsic(loader, suffix, node):
    name = suffix if suffix == "Ref" else "Fn::" + suffix
    if isinstance(node, yaml.ScalarNode):
        value = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node)
    else:
        value = loader.construct_mapping(node)
    return {name: value}


Loader.add_multi_constructor("!", intrinsic)


def template():
    return yaml.load(TEMPLATE.read_text(), Loader=Loader)


def values(*, bucket_key=False):
    return {
        "AWS::AccountId": ACCOUNT, "AWS::Region": REGION, "AWS::Partition": "aws",
        "AWS::URLSuffix": "amazonaws.com", "AWS::StackName": "aigp-native-read",
        "AWS::StackId": "stack:owned", "ExpectedAccountId": ACCOUNT, "ExpectedRegion": REGION,
        "CodeBucket": "owned-code", "CodeKey": "console/" + "a" * 40 + "/" + "b" * 64 + ".zip",
        "CodeObjectVersion": "code-version", "CodeSha256": "c" * 43 + "=",
        "SourceRevision": "a" * 40, "InventoryBucket": "owned-inventory",
        "InventoryKey": "approved-platform/native-read/" + "d" * 64 + ".json",
        "InventoryObjectVersion": "inventory-version", "InventorySha256": "d" * 64,
        "InventoryBucketKeyEnabled": "true" if bucket_key else "false",
        "PlatformEncryptionKeyId": "12345678-1234-1234-1234-123456789abc",
        "CognitoUserPoolId": "us-west-2_ApprovedPool", "ConsoleApiRoleName": "owned-console-api",
    }


def render(value, parameters):
    """Interpret only the finite intrinsics used by this permission template."""
    if isinstance(value, list):
        return [render(item, parameters) for item in value]
    if not isinstance(value, dict):
        return value
    if set(value) == {"Ref"}:
        ref = value["Ref"]
        return parameters.get(ref, {
            "VerifierVersion": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:owned-native-read:7",
            "VerifierLog": "/aigp/console/aigp-native-read/read-verifier",
        }.get(ref, "resource:" + ref))
    if set(value) == {"Fn::Sub"}:
        return re.sub(r"\$\{([^}]+)}", lambda match: parameters[match.group(1)], value["Fn::Sub"])
    if set(value) == {"Fn::If"}:
        condition, yes, no = value["Fn::If"]
        assert condition == "InventoryUsesBucketKey"
        return render(yes if parameters["InventoryBucketKeyEnabled"] == "true" else no, parameters)
    if set(value) == {"Fn::GetAtt"}:
        assert value["Fn::GetAtt"] == ["VerifierLog", "Arn"]
        return f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aigp/console/aigp-native-read/read-verifier:*"
    if set(value) == {"Fn::Equals"}:
        left, right = render(value["Fn::Equals"], parameters)
        return left == right
    return {key: render(item, parameters) for key, item in value.items()}


def statements(*, bucket_key=False):
    return render(template()["Resources"]["VerifierRole"]["Properties"]["Policies"][0][
        "PolicyDocument"]["Statement"], values(bucket_key=bucket_key))


def allows(action, resource, context, *, bucket_key=False):
    for statement in statements(bucket_key=bucket_key):
        actions = statement["Action"]
        if action not in (actions if isinstance(actions, list) else [actions]):
            continue
        # Logging is intentionally scoped to this exact owned group and its
        # streams. Other permissions in this template contain no wildcard.
        target = statement["Resource"]
        if resource != target and not (
            target.endswith(":*") and resource.startswith(target[:-1])
        ):
            continue
        if all(context.get(key) == expected for key, expected in
               statement.get("Condition", {}).get("StringEquals", {}).items()):
            return True
    return False


def test_resource_inventory_has_only_private_bounded_function_role_log_version_permission():
    t = template()
    resources = t["Resources"]
    assert {name: value["Type"] for name, value in resources.items()} == {
        "VerifierLog": "AWS::Logs::LogGroup", "VerifierRole": "AWS::IAM::Role",
        "VerifierFunction": "AWS::Lambda::Function", "VerifierVersion": "AWS::Lambda::Version",
        "ConsoleApiInvocation": "AWS::Lambda::Permission",
    }
    function = resources["VerifierFunction"]["Properties"]
    assert function["Runtime"] == "python3.12" and function["Architectures"] == ["arm64"]
    assert (function["Timeout"], function["MemorySize"], function["ReservedConcurrentExecutions"]) == (15, 256, 2)
    assert function["Handler"] == "aigp_console_api.providers.aws.coordination_read_verifier.lambda_handler"
    assert "VpcConfig" not in function and "Layers" not in function
    assert "ManagedPolicyArns" not in resources["VerifierRole"]["Properties"]
    assert resources["VerifierRole"]["Properties"]["AssumeRolePolicyDocument"]["Statement"] == [{
        "Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole",
    }]


def test_account_and_region_rules_reject_foreign_deployment_before_resources():
    assertions = template()["Rules"]["FencedDeployment"]["Assertions"]
    assert all(render(row["Assert"], values()) for row in assertions)
    for field in ("ExpectedAccountId", "ExpectedRegion"):
        foreign = values()
        foreign[field] = "foreign"
        assert not all(render(row["Assert"], foreign) for row in assertions)


def test_exact_pool_read_does_not_grant_other_pool_or_mutation_or_public_api_permission():
    pool = f"arn:aws:cognito-idp:{REGION}:{ACCOUNT}:userpool/us-west-2_ApprovedPool"
    assert allows("cognito-idp:DescribeUserPoolClient", pool, {})
    for other in (pool + "Sibling", pool.replace(ACCOUNT, "999999999999"), pool.replace(REGION, "eu-west-1")):
        assert not allows("cognito-idp:DescribeUserPoolClient", other, {})
    for action in ("cognito-idp:CreateUserPoolClient", "cognito-idp:AdminGetUser",
                   "secretsmanager:GetSecretValue", "dynamodb:PutItem", "kms:Sign",
                   "lambda:InvokeFunction", "s3:GetObject"):
        assert not allows(action, pool, {})
    actions = {action for row in statements() for action in
               (row["Action"] if isinstance(row["Action"], list) else [row["Action"]])}
    assert actions == {"cognito-idp:DescribeUserPoolClient", "s3:GetObjectVersion",
                       "kms:Decrypt", "logs:CreateLogStream", "logs:PutLogEvents"}


def test_inventory_reads_require_exact_object_version_and_bucket_owner():
    resource = f"arn:aws:s3:::owned-inventory/{values()['InventoryKey']}"
    context = {"s3:VersionId": "inventory-version", "s3:ResourceAccount": ACCOUNT}
    assert allows("s3:GetObjectVersion", resource, context)
    for key, replacement in (("s3:VersionId", "latest"), ("s3:ResourceAccount", "999999999999")):
        changed = {**context, key: replacement}
        assert not allows("s3:GetObjectVersion", resource, changed)
    for missing in context:
        changed = deepcopy(context)
        changed.pop(missing)
        assert not allows("s3:GetObjectVersion", resource, changed)
    assert not allows("s3:GetObjectVersion", resource + ".sibling", context)
    assert not allows("s3:GetObject", resource, context)
    env = template()["Resources"]["VerifierFunction"]["Properties"]["Environment"]["Variables"]
    assert env == {
        "AIGP_NATIVE_READ_ACCOUNT_ID": {"Ref": "AWS::AccountId"},
        "AIGP_NATIVE_READ_REGION": {"Ref": "AWS::Region"},
        "AIGP_NATIVE_READ_INVENTORY_BUCKET": {"Ref": "InventoryBucket"},
        "AIGP_NATIVE_READ_INVENTORY_KEY": {"Ref": "InventoryKey"},
        "AIGP_NATIVE_READ_INVENTORY_VERSION": {"Ref": "InventoryObjectVersion"},
        "AIGP_NATIVE_READ_INVENTORY_SHA256": {"Ref": "InventorySha256"},
        "AIGP_CONSOLE_AUTH_MODE": "oidc",  # S4: check_cfn A1
    }


@pytest.mark.parametrize("bucket_key", [False, True])
def test_inventory_kms_decryption_is_exact_key_account_service_and_selected_context(bucket_key):
    key = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/{values()['PlatformEncryptionKeyId']}"
    bucket = "arn:aws:s3:::owned-inventory"
    obj = bucket + "/" + values()["InventoryKey"]
    context = {"kms:CallerAccount": ACCOUNT, "kms:ViaService": f"s3.{REGION}.amazonaws.com",
               "kms:EncryptionContext:aws:s3:arn": bucket if bucket_key else obj}
    assert allows("kms:Decrypt", key, context, bucket_key=bucket_key)
    for field, value in (("kms:CallerAccount", "999999999999"), ("kms:ViaService", "lambda.us-west-2.amazonaws.com"),
                         ("kms:EncryptionContext:aws:s3:arn", obj if bucket_key else bucket)):
        assert not allows("kms:Decrypt", key, {**context, field: value}, bucket_key=bucket_key)
    for missing in context:
        changed = deepcopy(context)
        changed.pop(missing)
        assert not allows("kms:Decrypt", key, changed, bucket_key=bucket_key)
    assert not allows("kms:Decrypt", key + "-foreign", context, bucket_key=bucket_key)
    assert not allows("kms:GenerateDataKey", key, context, bucket_key=bucket_key)
    assert not allows("kms:Sign", key, context, bucket_key=bucket_key)


def test_credential_bearing_role_can_write_only_its_existing_owned_log_streams():
    log = f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aigp/console/aigp-native-read/read-verifier:stream"
    assert allows("logs:PutLogEvents", log, {})
    assert not allows("logs:PutLogEvents", log.replace("read-verifier", "console-api"), {})
    assert not allows("logs:CreateLogGroup", log, {})
    resource = template()["Resources"]["VerifierLog"]
    assert resource["DeletionPolicy"] == {"Ref": "NamedDataDeletionPolicy"}
    assert resource["UpdateReplacePolicy"] == {"Ref": "DataDeletionPolicy"}
    assert resource["Properties"]["RetentionInDays"] == {"Ref": "LogRetentionDays"}
    parameters = template()["Parameters"]
    assert parameters["DataDeletionPolicy"]["Default"] == "Retain"
    assert parameters["LogRetentionDays"]["Default"] == 30
    assert resource["Properties"]["KmsKeyId"] == {
        "Fn::Sub": "arn:${AWS::Partition}:kms:${AWS::Region}:${AWS::AccountId}:key/${PlatformEncryptionKeyId}",
    }
    logging = template()["Resources"]["VerifierFunction"]["Properties"]["LoggingConfig"]
    assert logging == {"LogGroup": {"Ref": "VerifierLog"}, "LogFormat": "JSON",
                       "ApplicationLogLevel": "WARN", "SystemLogLevel": "WARN"}


def test_invocation_is_only_exact_api_principal_and_retained_numeric_version_with_code_guard():
    resources = template()["Resources"]
    permission = render(resources["ConsoleApiInvocation"]["Properties"], values())
    assert permission == {
        "Action": "lambda:InvokeFunction",
        "FunctionName": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:owned-native-read:7",
        "Principal": f"arn:aws:iam::{ACCOUNT}:role/owned-console-api",
    }
    assert permission["FunctionName"] != permission["FunctionName"].rsplit(":", 1)[0]
    version = resources["VerifierVersion"]
    assert version["DeletionPolicy"] == version["UpdateReplacePolicy"] == "Retain"
    assert version["Properties"]["CodeSha256"] == {"Ref": "CodeSha256"}
    params = template()["Parameters"]
    for name in ("CodeObjectVersion", "InventoryObjectVersion"):
        assert not re.fullmatch(params[name]["AllowedPattern"], "null")
        assert re.fullmatch(params[name]["AllowedPattern"], "genuine.version_123")
    # Publishing a different inventory S3 version forces a new immutable
    # function version; the deliberately bounded VersionId keeps Description
    # under Lambda's 256-character API limit.
    changed = {**values(), "InventoryObjectVersion": "v" * 128}
    description = render(version["Properties"]["Description"], changed)
    assert len(description) <= 256
    assert render(version["Properties"]["Description"], values()) != description
