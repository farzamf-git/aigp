"""Evaluate real stage policies against exact KMS request contexts.

These local condition probes are not native IAM or Gateway acceptance. An
unhandled IAM operator fails the evaluator rather than silently disappearing.
"""
import copy
import importlib.util
import re
from datetime import datetime
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

from apps.console.api.tests.test_shared_gateway_bootstrap import load_yaml

ROOT = Path(__file__).resolve().parents[4]
ACCOUNT, REGION = "123456789012", "us-west-2"
KEY = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
GATEWAY = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:gateway/aigp-shared-gateway-ab123"
CONTEXT = "kms:EncryptionContext:aws:bedrock-agentcore-gateway:arn"
OBSERVED_ACCOUNT_CONTEXT = "kms:EncryptionContext:accountId"
OBSERVED_ID_CONTEXT = "kms:EncryptionContext:gatewayId"
ENGINE_CONTEXT = "kms:EncryptionContext:aws:bedrock-agentcore-policy:policy-engine-arn"
ENGINE = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:policy-engine/aigp_shared_routes-ab123"
BEFORE, DEADLINE = "2026-10-25T12:09:59Z", "2026-10-25T12:10:00Z"
_SPEC = importlib.util.spec_from_file_location("shared_gateway_kms_host", ROOT / "apps/console/infra/tools/host.py")
hosting = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(hosting)
PLANNED = hosting.load_planned_template(ROOT / "apps/console/infra/templates/shared-gateway-execution-role.yaml")


def rendered(stage, next_engine=""):
    template = copy.deepcopy(PLANNED)  # the role's policies rendered from the catalog grants (T8.11)
    params = {
        "Stage": stage, "AWS::Partition": "aws", "AWS::Region": REGION,
        "AWS::AccountId": ACCOUNT, "GatewayName": "aigp-shared-gateway",
        "ExactGatewayArn": GATEWAY, "PlatformEncryptionKeyArn": KEY,
        "PolicyEngineArn": f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:policy-engine/aigp_shared_routes-ab123",
        "BootstrapExpiresAt": DEADLINE, "AWS::NoValue": None, "PermissionsBoundaryArn": "",
        "RequestInterceptorLambdaArn": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:aigp-request",
        "ResponseInterceptorLambdaArn": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:aigp-response",
        "CatalogProfileArns": f"arn:aws:bedrock:{REGION}:{ACCOUNT}:inference-profile/us.anthropic.claude-haiku-5-5",
        "CatalogDestinationModelArns": f"arn:aws:bedrock:{REGION}::foundation-model/anthropic.claude-haiku-5-5",
        "ToolFunctionArns": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:probe-search-docs",
        "RuntimeTargetCredentialProviderArn": "", "NextPolicyEngineName": next_engine,
    }
    conditions = {}

    def resolve(value):
        if isinstance(value, list):
            return [result for item in value if (result := resolve(item)) is not None]
        if not isinstance(value, dict):
            return value
        if set(value) == {"Ref"}:
            return params[value["Ref"]]
        if set(value) == {"Fn::Sub"}:
            text, local = value["Fn::Sub"] if isinstance(value["Fn::Sub"], list) else (value["Fn::Sub"], {})
            names = {**params, **{key: resolve(item) for key, item in local.items()}}
            return re.sub(r"\$\{([^}]+)\}", lambda match: names[match[1]], text)
        if set(value) == {"Fn::Equals"}:
            left, right = resolve(value["Fn::Equals"])
            return left == right
        if set(value) == {"Fn::Not"}:
            return not resolve(value["Fn::Not"][0])
        if set(value) == {"Fn::Split"}:
            delimiter, selected = resolve(value["Fn::Split"])
            return selected.split(delimiter)
        if set(value) == {"Fn::Select"}:
            index, selected = resolve(value["Fn::Select"])
            return selected[int(index)]
        if set(value) == {"Fn::If"}:
            name, yes, no = value["Fn::If"]
            return resolve(yes if conditions[name] else no)
        return {key: resolve(item) for key, item in value.items()}

    conditions.update((key, resolve(expr)) for key, expr in template["Conditions"].items())
    return resolve(template["Resources"]["GatewayExecutionRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"])


def matches(statement, action, resource, context):
    if action not in statement["Action"] or not fnmatchcase(resource, statement["Resource"]):
        return False
    for operator, entries in statement.get("Condition", {}).items():
        for key, expected in entries.items():
            actual = context.get(key)
            if operator == "StringEquals":
                valid = actual == expected
            elif operator == "StringLike":
                valid = isinstance(actual, str) and fnmatchcase(actual, expected)
            elif operator == "DateLessThan":
                valid = actual is not None and datetime.fromisoformat(actual.replace("Z", "+00:00")) < datetime.fromisoformat(expected.replace("Z", "+00:00"))
            elif operator == "ForAllValues:StringEquals":
                valid = isinstance(actual, list) and all(item in expected for item in actual)
            elif operator == "Null":
                valid = (actual is None or actual == []) == (expected == "true")
            else:
                raise AssertionError(f"Unhandled IAM operator: {operator}")
            if not valid:
                return False
    return True


def allowed(stage, action, resource=KEY, next_engine="", **updates):
    context = {
        "kms:ViaService": f"bedrock-agentcore.{REGION}.amazonaws.com",
        CONTEXT: GATEWAY, "aws:CurrentTime": BEFORE,
        "kms:GrantConstraintType": "EncryptionContextSubset",
        "kms:GrantOperations": ["Decrypt", "GenerateDataKey"],
        **updates,
    }
    statements = rendered(stage, next_engine)
    relevant = [statement for statement in statements if matches(statement, action, resource, context)]
    return any(statement["Effect"] == "Allow" for statement in relevant) and not any(statement["Effect"] == "Deny" for statement in relevant)


@pytest.mark.parametrize("action", ["kms:DescribeKey", "kms:Decrypt", "kms:GenerateDataKey", "kms:CreateGrant"])
def test_bootstrap_kms_identity_permissions_expire_for_already_assumed_sessions(action):
    assert allowed("bootstrap", action)
    for deadline in (DEADLINE, "2026-10-25T12:11:00Z", None):
        assert not allowed("bootstrap", action, **{"aws:CurrentTime": deadline})
    for service in (None, "kms.us-west-2.amazonaws.com"):
        assert not allowed("bootstrap", action, **{"kms:ViaService": service})
    assert not allowed("bootstrap", action, resource=KEY.replace(ACCOUNT, "999999999999"))


@pytest.mark.parametrize("stage", ["bootstrap", "pinned", "final"])
@pytest.mark.parametrize("action", ["kms:Decrypt", "kms:GenerateDataKey", "kms:CreateGrant"])
def test_gateway_crypto_rejects_missing_foreign_or_cross_service_context(stage, action):
    assert allowed(stage, action)
    for arn in (None, "*", GATEWAY.replace(REGION, "us-east-1"),
                GATEWAY.replace(ACCOUNT, "999999999999"),
                GATEWAY.replace("aigp-shared-gateway", "foreign")):
        assert not allowed(stage, action, **{CONTEXT: arn})


@pytest.mark.parametrize("stage", ["bootstrap", "pinned", "final"])
def test_grants_require_context_subset_and_nonempty_exact_operation_allowlist(stage):
    assert allowed(stage, "kms:CreateGrant")
    assert allowed(stage, "kms:CreateGrant", **{"kms:GrantOperations": ["Decrypt"]})
    for operations in (None, [], ["Encrypt"], ["Decrypt", "Sign"], ["ReEncryptFrom"], ["CreateGrant"]):
        assert not allowed(stage, "kms:CreateGrant", **{"kms:GrantOperations": operations})
    for constraint in (None, "", "EncryptionContextEquals"):
        assert not allowed(stage, "kms:CreateGrant", **{"kms:GrantConstraintType": constraint})


@pytest.mark.parametrize("stage", ["pinned", "final"])
def test_pinning_removes_all_bootstrap_prefixes_and_keeps_one_exact_gateway(stage):
    assert allowed("bootstrap", "kms:CreateGrant", **{CONTEXT: GATEWAY + "sibling"})
    assert not allowed(stage, "kms:CreateGrant", **{CONTEXT: GATEWAY + "sibling"})
    assert not any(statement["Sid"].startswith("Bootstrap") for statement in rendered(stage))
    assert allowed(stage, "kms:GenerateDataKey", **{"aws:CurrentTime": "2026-10-25T13:00:00Z"})


@pytest.mark.parametrize("stage", ["bootstrap", "pinned", "final"])
def test_no_unreviewed_kms_operations(stage):
    for action in ("kms:Encrypt", "kms:Sign", "kms:ReEncryptFrom", "kms:PutKeyPolicy", "kms:ScheduleKeyDeletion"):
        assert not allowed(stage, action)


def preflight(**updates):
    return {
        CONTEXT: None,
        "kms:ViaService": None,
        "kms:EncryptionContextKeys": None,
        OBSERVED_ACCOUNT_CONTEXT: ACCOUNT,
        OBSERVED_ID_CONTEXT: GATEWAY.rsplit("/", 1)[1],
        "aws:PrincipalAccount": ACCOUNT,
        "aws:userid": "AROATESTEXACTROLE:GenesisMCPTargetTargetEncryption",
        **updates,
    }


def test_observed_bootstrap_data_permission_has_no_contextless_or_grant_exception():
    for action in ("kms:Decrypt", "kms:GenerateDataKey"):
        assert allowed("bootstrap", action, **preflight())
        assert not allowed("bootstrap", action, **preflight(**{
            OBSERVED_ACCOUNT_CONTEXT: None, OBSERVED_ID_CONTEXT: None,
        }))
    for action in ("kms:CreateGrant", "kms:Encrypt", "kms:Sign"):
        assert not allowed("bootstrap", action, **preflight())


@pytest.mark.parametrize("session", [
    None, "", "AROATESTEXACTROLE:caller", "AROATESTEXACTROLE:GenesisMCPTargetTargetEncryptionExtra",
    "GenesisMCPTargetTargetEncryption", "AROATESTEXACTROLE:GenesisMCPTargetTargetEncryption:caller",
])
def test_key_preflight_rejects_missing_or_different_caller_session(session):
    for action in ("kms:Decrypt", "kms:GenerateDataKey"):
        assert not allowed("bootstrap", action, **preflight(**{"aws:userid": session}))


@pytest.mark.parametrize("context_keys", [
    ["aws:bedrock-agentcore-gateway:arn"], ["aws:logs:arn"], ["caller-supplied"],
])
def test_observed_context_permits_extra_crypto_metadata_without_bypassing_identifiers(context_keys):
    assert allowed(
        "bootstrap", "kms:GenerateDataKey",
        **preflight(**{"kms:EncryptionContextKeys": context_keys}),
    )
    assert allowed("bootstrap", "kms:Decrypt", **preflight(**{"kms:EncryptionContextKeys": context_keys}))
    assert not allowed("bootstrap", "kms:CreateGrant", **preflight(**{"kms:EncryptionContextKeys": context_keys}))
    for missing in (OBSERVED_ID_CONTEXT, OBSERVED_ACCOUNT_CONTEXT):
        for action in ("kms:Decrypt", "kms:GenerateDataKey"):
            assert not allowed("bootstrap", action, **preflight(**{
                "kms:EncryptionContextKeys": context_keys, missing: None,
            }))


def test_key_preflight_keeps_exact_key_global_principal_account_and_expiration():
    assert not allowed(
        "bootstrap", "kms:GenerateDataKey",
        resource=KEY.replace(ACCOUNT, "999999999999"), **preflight(),
    )
    assert not allowed(
        "bootstrap", "kms:GenerateDataKey",
        resource=KEY.replace("aaaaaaaa", "bbbbbbbb"), **preflight(),
    )
    # This service-role preflight is not assumed to be a forward-access session.
    assert allowed("bootstrap", "kms:GenerateDataKey", **preflight(**{"kms:ViaService": None}))
    for caller in (None, "", "999999999999", "*"):
        assert not allowed(
            "bootstrap", "kms:GenerateDataKey",
            **preflight(**{"aws:PrincipalAccount": caller}),
        )
    for when in (None, DEADLINE, "2026-10-25T12:11:00Z"):
        assert not allowed(
            "bootstrap", "kms:GenerateDataKey",
            **preflight(**{"aws:CurrentTime": when}),
        )


def test_normal_gateway_crypto_keeps_via_service_after_preflight_exception():
    for stage in ("bootstrap", "pinned", "final"):
        for action in ("kms:Decrypt", "kms:GenerateDataKey", "kms:CreateGrant"):
            assert not allowed(stage, action, **{"kms:ViaService": None})
    # The documented ARN/FAS variant stays constrained even when the separately
    # observed accountId/gatewayId variant supports direct role requests.
    assert not allowed("bootstrap", "kms:GenerateDataKey", **preflight(**{
        "kms:ViaService": None, OBSERVED_ID_CONTEXT: None,
    }))


@pytest.mark.parametrize("stage", ["bootstrap", "pinned", "final"])
@pytest.mark.parametrize("action", ["kms:Decrypt", "kms:GenerateDataKey"])
def test_observed_gateway_context_requires_exact_account_key_and_gateway_scope(stage, action):
    assert allowed(stage, action, **preflight())
    for account in (None, "", "*", "999999999999"):
        assert not allowed(stage, action, **preflight(**{OBSERVED_ACCOUNT_CONTEXT: account}))
        assert not allowed(stage, action, **preflight(**{"aws:PrincipalAccount": account}))
    for gateway in (None, "", "*", "foreign-ab123", GATEWAY, "aigp-shared-gateway"):
        assert not allowed(stage, action, **preflight(**{OBSERVED_ID_CONTEXT: gateway}))
    for key in (KEY.replace("aaaaaaaa", "bbbbbbbb"), KEY.replace(ACCOUNT, "999999999999"),
                KEY.replace(REGION, "us-east-1")):
        assert not allowed(stage, action, resource=key, **preflight())


@pytest.mark.parametrize("action", ["kms:Decrypt", "kms:GenerateDataKey"])
def test_observed_prefix_expires_and_pinned_id_rejects_siblings_without_session_assumptions(action):
    sibling = GATEWAY.rsplit("/", 1)[1] + "-sibling"
    assert allowed("bootstrap", action, **preflight(**{OBSERVED_ID_CONTEXT: sibling}))
    for when in (None, DEADLINE, "2026-10-25T12:11:00Z"):
        assert not allowed("bootstrap", action, **preflight(**{"aws:CurrentTime": when}))
    for stage in ("pinned", "final"):
        assert not allowed(stage, action, **preflight(**{OBSERVED_ID_CONTEXT: sibling}))
        for session in (None, "AROATESTEXACTROLE:later-runtime-session"):
            assert allowed(stage, action, **preflight(**{
                "aws:userid": session, "aws:CurrentTime": "2026-10-25T13:00:00Z",
            }))


@pytest.mark.parametrize("stage", ["bootstrap", "pinned", "final"])
def test_observed_data_context_cannot_create_grants_or_sign_encrypt_modify_keys(stage):
    for action in ("kms:CreateGrant", "kms:Sign", "kms:Encrypt", "kms:ReEncryptFrom",
                   "kms:PutKeyPolicy", "kms:ScheduleKeyDeletion"):
        assert not allowed(stage, action, **preflight())


def test_exact_gateway_parameter_rejects_malformed_arn_suffix_extraction():
    template = load_yaml((ROOT / "apps/console/infra/templates/shared-gateway-execution-role.yaml").read_text())
    pattern = template["Parameters"]["ExactGatewayArn"]["AllowedPattern"]
    assert re.fullmatch(pattern, GATEWAY)
    for value in (GATEWAY + "/extra", GATEWAY + "*", "gateway/aigp-shared-gateway-ab123",
                  "arn:exact-observed", GATEWAY.rsplit("/", 1)[0] + "/"):
        assert re.fullmatch(pattern, value) is None
    assert GATEWAY.split("/")[1] == "aigp-shared-gateway-ab123"


@pytest.mark.parametrize("stage", ["bootstrap", "pinned", "final"])
def test_direct_engine_read_stays_bound_to_exact_key_and_engine_context(stage):
    context = {CONTEXT: None, ENGINE_CONTEXT: ENGINE, "kms:ViaService": None}
    assert allowed(stage, "kms:Decrypt", **context)
    for action in ("kms:GenerateDataKey", "kms:CreateGrant", "kms:Encrypt", "kms:Sign"):
        assert not allowed(stage, action, **context)
    for wrong in (None, "*", ENGINE + "-other", ENGINE.replace(REGION, "us-east-1"),
                  ENGINE.replace(ACCOUNT, "999999999999"), GATEWAY):
        assert not allowed(stage, "kms:Decrypt", **{**context, ENGINE_CONTEXT: wrong})
    for wrong_key in (KEY.replace("aaaaaaaa", "bbbbbbbb"), KEY.replace(ACCOUNT, "999999999999")):
        assert not allowed(stage, "kms:Decrypt", resource=wrong_key, **context)


def test_engine_switch_grants_only_the_named_next_engine_and_only_while_named():
    # np 15 Nov: attaching the new engine validates as this role before role-final can name its ARN.
    nxt = f"arn:aws:bedrock-agentcore:{REGION}:{ACCOUNT}:policy-engine/aigp_np_gw_routes2-abcdefghij"
    context = {CONTEXT: None, ENGINE_CONTEXT: nxt, "kms:ViaService": None}
    assert not allowed("final", "kms:Decrypt", **context)
    assert allowed("final", "kms:Decrypt", next_engine="aigp_np_gw_routes2", **context)
    for wrong in (nxt.replace("routes2-", "routes3-"), nxt.replace(ACCOUNT, "999999999999"), GATEWAY):
        assert not allowed("final", "kms:Decrypt", next_engine="aigp_np_gw_routes2", **{**context, ENGINE_CONTEXT: wrong})
    assert not allowed("final", "kms:GenerateDataKey", next_engine="aigp_np_gw_routes2", **context)


@pytest.mark.parametrize("stage", ["bootstrap", "pinned", "final"])
def test_direct_engine_read_cannot_decrypt_gateway_or_other_service_ciphertext(stage):
    for context in ({}, {CONTEXT: GATEWAY}, {"kms:EncryptionContext:aws:logs:arn": "log:foreign"},
                    {"kms:EncryptionContext:aws:dynamodb:tableName": "foreign"}):
        assert not allowed(
            stage, "kms:Decrypt", **{CONTEXT: None, "kms:ViaService": None, **context},
        )


def test_native_sdk_exposes_create_time_key_but_schema_cannot_prove_update_acceptance():
    from botocore.session import Session
    service = Session().get_service_model("bedrock-agentcore-control")
    assert "kmsKeyArn" in service.operation_model("CreateGateway").input_shape.members
    assert "kmsKeyArn" in service.operation_model("UpdateGateway").input_shape.members
    # Both fields existing does not prove changing a service-default key works.


def target_context(**updates):
    """Native successful target GDK exposed ARN context and direct role session."""
    return {
        CONTEXT: GATEWAY, "kms:ViaService": None,
        OBSERVED_ACCOUNT_CONTEXT: None, OBSERVED_ID_CONTEXT: None,
        ENGINE_CONTEXT: None, "aws:PrincipalAccount": ACCOUNT,
        "aws:userid": "AROATESTEXACTROLE:GenesisEndpointEncryption",
        **updates,
    }


@pytest.mark.parametrize("stage", ["pinned", "final"])
@pytest.mark.parametrize("action", ["kms:GenerateDataKey", "kms:Decrypt"])
def test_native_target_direct_encryption_requires_exact_gateway_role_context(stage, action):
    assert allowed(stage, action, **target_context())
    for wrong in (None, "*", GATEWAY + "-sibling", GATEWAY.replace(ACCOUNT, "999999999999"),
                  GATEWAY.replace(REGION, "us-east-1")):
        assert not allowed(stage, action, **target_context(**{CONTEXT: wrong}))
    for account in (None, "", "*", "999999999999"):
        assert not allowed(stage, action, **target_context(**{"aws:PrincipalAccount": account}))
    # Session naming is observed diagnostic evidence, not a stable runtime
    # contract. The dedicated role and exact Gateway context are the fence.
    for session in (None, "AROATESTEXACTROLE:later-native-runtime-session"):
        assert allowed(stage, action, **target_context(**{"aws:userid": session}))
    for key in (KEY.replace("aaaaaaaa", "bbbbbbbb"), KEY.replace(ACCOUNT, "999999999999"),
                KEY.replace(REGION, "us-east-1")):
        assert not allowed(stage, action, resource=key, **target_context())


def test_target_context_is_never_a_bootstrap_discovery_or_unpriced_effect_permission():
    for stage in ("bootstrap", "pinned", "final"):
        for action in ("kms:CreateGrant", "kms:Encrypt", "kms:Sign", "kms:ReEncryptFrom",
                       "kms:PutKeyPolicy"):
            assert not allowed(stage, action, **target_context())
        target_statements = [statement for statement in rendered(stage)
                             if statement["Sid"] == "ExactObservedTargetEncryptionContext"]
        assert len(target_statements) == (0 if stage == "bootstrap" else 1)
        for statement in target_statements:
            assert statement["Action"] == ["kms:Decrypt", "kms:GenerateDataKey"]
            assert statement["Condition"] == {"StringEquals": {
                "aws:PrincipalAccount": ACCOUNT, CONTEXT: GATEWAY,
            }}
    for action in ("kms:GenerateDataKey", "kms:Decrypt"):
        assert not allowed("bootstrap", action, **target_context())
        # No future targetName/accountId/endpointId requirement is invented.
        assert allowed("pinned", action, **target_context(**{
            "kms:EncryptionContextKeys": ["aws:bedrock-agentcore-gateway:arn", "aws-crypto-public-key"],
        }))
        assert not allowed("pinned", action, **target_context(**{CONTEXT: None}))


def test_kms_access_matrix_rows_match_the_rendered_role_in_every_stage():
    """Plan F1.1 and EXE-3: the matrix is written before the deploy and stays equal to the policy."""
    matrix = load_yaml((ROOT / "apps/console/infra/kms-access-matrix/external/platform-encryption.yaml").read_text())
    rows = {row["sid"]: row for row in matrix["rows"]}
    rendered_rows = {}
    for stage in ("bootstrap", "pinned", "final"):
        for statement in rendered(stage):
            actions = [item for item in statement["Action"] if item.startswith("kms:")]
            if not actions:
                continue
            keys = sorted(key.removeprefix("kms:EncryptionContext:") for entries in statement.get("Condition", {}).values()
                          for key in entries if key.startswith("kms:EncryptionContext:"))
            entry = rendered_rows.setdefault(statement["Sid"], {"operations": actions, "keys": keys, "stages": []})
            entry["stages"].append(stage)
    assert set(rows) == set(rendered_rows)
    for sid, entry in rendered_rows.items():
        assert rows[sid]["operations"] == entry["operations"], sid
        assert sorted(rows[sid]["encryption_context_keys"]) == entry["keys"], sid
        assert rows[sid]["stages"] == entry["stages"], sid
