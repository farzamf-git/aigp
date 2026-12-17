"""G6a: the spoke-* prefix guard refuses other demos' groups before any Cognito call (risk 33, L3)."""

from __future__ import annotations

from pathlib import Path

import boto3
import pytest
import yaml
from botocore.stub import Stubber

from aigp_console_api.identity_prefix_guard import GroupOutsidePrefix, assert_spoke_group
from aigp_console_api.providers.aws.spoke_groups import (
    CognitoSpokeGroups,
    spoke_groups_from_environment,
)
from aigp_console_api.spokes import GroupExists

ROOT = Path(__file__).resolve().parents[4]
POOL = "us-west-2_EXAMPLE11"


class _Loader(yaml.SafeLoader):
    pass


_Loader.add_multi_constructor("!", lambda loader, suffix, node: (
    loader.construct_sequence(node) if isinstance(node, yaml.SequenceNode)
    else loader.construct_mapping(node) if isinstance(node, yaml.MappingNode) else loader.construct_scalar(node)))


def groups():
    client = boto3.client("cognito-idp", region_name="us-west-2", aws_access_key_id="x", aws_secret_access_key="x")
    return CognitoSpokeGroups(client=client, user_pool_id=POOL), Stubber(client)


@pytest.mark.parametrize("name", ["console-admin", "finops-admins", "coa-admins", "spoke-", "Spoke-demo",
                                  "spoke-demo ", "xspoke-demo", "spoke-demo/../console-admin", None])
def test_guard_refuses_every_group_outside_spoke_before_any_cognito_call(name):
    adapter, stub = groups()
    with stub:  # no responses queued: any Cognito call fails the test
        for call in (lambda: adapter.delete_group(name), lambda: adapter.create_group(name, description="saga"),
                     lambda: adapter.group_description(name)):
            with pytest.raises(GroupOutsidePrefix):
                call()
        stub.assert_no_pending_responses()


def test_spoke_groups_reach_cognito_and_map_its_errors():
    adapter, stub = groups()
    stub.add_client_error("create_group", "GroupExistsException",
                          expected_params={"UserPoolId": POOL, "GroupName": "spoke-demo", "Description": "saga"})
    stub.add_response("get_group", {"Group": {"GroupName": "spoke-demo", "Description": "saga"}},
                      {"UserPoolId": POOL, "GroupName": "spoke-demo"})
    stub.add_client_error("delete_group", "ResourceNotFoundException")
    with stub:
        with pytest.raises(GroupExists):
            adapter.create_group("spoke-demo", description="saga")
        assert adapter.group_description("spoke-demo") == "saga"
        adapter.delete_group("spoke-demo")  # already deleted
    assert assert_spoke_group("spoke-demo") == "spoke-demo"


def test_the_adapter_has_no_membership_call():
    assert not [name for name in dir(CognitoSpokeGroups) if "user" in name.lower() or "member" in name.lower()]


def test_the_pool_and_region_come_from_the_issuer_and_the_switch_is_off_by_default():
    assert spoke_groups_from_environment({}) is None
    with pytest.raises(RuntimeError):
        spoke_groups_from_environment({"AIGP_CONSOLE_SPOKE_GROUPS_ENABLED": "true",
                                       "AIGP_CONSOLE_JWT_ISSUER": "https://cognito-idp.us-east-1.amazonaws.com/" + POOL})
    adapter = spoke_groups_from_environment({
        "AIGP_CONSOLE_SPOKE_GROUPS_ENABLED": "true",
        "AIGP_CONSOLE_JWT_ISSUER": "https://cognito-idp.us-west-2.amazonaws.com/" + POOL})
    assert adapter._pool == POOL and adapter._client.meta.region_name == "us-west-2"


def test_the_console_role_gets_group_actions_only_and_no_membership_action():
    import importlib.util

    spec = importlib.util.spec_from_file_location("prefix_host", ROOT / "apps/console/infra/tools/host.py")
    hosting = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hosting)
    document = hosting.load_planned_template()  # the Console API role's policies rendered from the catalog (T3.1)
    assert document["Parameters"]["EnableSpokeGroups"]["Default"] == "false"
    found, membership = [], []

    def walk(node):
        if isinstance(node, dict):
            if node.get("Sid") == "ControllerSpokeGroups":
                found.append(node)
            if any(f"cognito-idp:{name}" in node.get("Action", ()) for name in ("AdminAddUserToGroup", "AdminRemoveUserFromGroup")):
                membership.append(node.get("Sid"))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(document["Resources"])
    assert membership == ["AdminIdentityInExistingPool"]  # CON-3 Admin only; never the Controller's group statement
    assert len(found) == 1
    assert found[0]["Action"] == ["cognito-idp:CreateGroup", "cognito-idp:GetGroup", "cognito-idp:DeleteGroup"]
    assert "userpool/${ExternalUserPoolId}" in found[0]["Resource"]["Fn::Sub"]
