"""The interceptor roles reach the approved configuration and the tables by the tables' own tags (T8.11)."""

import importlib.util
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[4]
SPEC = importlib.util.spec_from_file_location("shared_gateway_permission_host", ROOT / "apps/console/infra/tools/host.py")
hosting = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(hosting)
ACCOUNT, REGION = "123456789012", "us-west-2"


def role_statements():
    """Each interceptor role's Allow statements as host.py plans the stack (rendered from the catalog grants)."""
    from apps.console.api.tests.test_shared_gateway_bootstrap import resolve

    template = hosting.load_planned_template(ROOT / "apps/console/infra/templates/shared-interceptors.yaml")
    values = {"AWS::Partition": "aws", "AWS::Region": REGION, "AWS::AccountId": ACCOUNT, "AWS::URLSuffix": "amazonaws.com",
              **{name: f"stand-in-{name}" for name in template["Parameters"]},
              "ApprovedConfigurationBucket": "aigp-np-console-manifests", "PermissionsBoundaryArn": "",
              "CustomInterceptorVersionArns": "", "EnableTracing": "false"}
    conditions = {key: resolve(expr, values, {}) for key, expr in template["Conditions"].items()}
    return {role: [item for policy in resolve(template["Resources"][role]["Properties"], values, conditions)["Policies"]
                   for item in policy["PolicyDocument"]["Statement"] if isinstance(item, dict)]
            for role in ("RequestRole", "ResponseRole", "ReconcileRole", "ObservationRole")}


def test_a_new_clients_tagged_tables_are_reached_with_no_deploy_and_untagged_tables_are_not():
    """Acceptance (T8.11, interceptors): DynamoDB item actions on table/* by the tables' tags; the approved
    configuration and its key as before; no exact table list and no synthesis step."""
    from apps.console.api.tests.test_aigp_agents_wiring import allowed

    roles = role_statements()
    table = f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/second-client-ledger"
    client = {"aws:ResourceTag/aigp:application-ref": "application:second"}
    ledger, correlation, projection = ({**client, "aws:ResourceTag/aigp:component": c}
                                       for c in ("finops", "gateway", "observability"))
    for role in ("RequestRole", "ResponseRole", "ReconcileRole"):
        assert allowed(roles[role], "dynamodb:PutItem", table, ledger)
        assert not allowed(roles[role], "dynamodb:PutItem", table, {"aws:ResourceTag/aigp:component": "finops"})
        assert not allowed(roles[role], "dynamodb:PutItem", table)  # an untagged table
        # The shared ledger (no application): only the account/LoB counter rows.
        shared = {"aws:ResourceTag/aigp:component": "finops"}
        assert allowed(roles[role], "dynamodb:UpdateItem", table, {**shared, "dynamodb:LeadingKeys": ["budget#v2#_#lob"]})
        assert not allowed(roles[role], "dynamodb:UpdateItem", table, {**shared, "dynamodb:LeadingKeys": ["hold#1"]})
    assert allowed(roles["RequestRole"], "dynamodb:PutItem", table, correlation)
    assert not allowed(roles["ReconcileRole"], "dynamodb:PutItem", table, correlation)
    # Only the after-answer sweeper writes observations, on the projection's own rows.
    rows = {**projection, "dynamodb:LeadingKeys": ["application-environment:second-np"]}
    assert allowed(roles["ObservationRole"], "dynamodb:PutItem", table, rows)
    assert not any(allowed(roles[role], "dynamodb:PutItem", table, rows)
                   for role in ("RequestRole", "ResponseRole", "ReconcileRole"))
    assert not allowed(roles["ObservationRole"], "dynamodb:PutItem", table, ledger)
    # The sweep queries its index (indexes inherit the table's tags) on its own key only.
    index = table + "/index/pending-expiry"
    assert allowed(roles["ObservationRole"], "dynamodb:Query", index, {**correlation, "dynamodb:LeadingKeys": ["observation-pending"]})
    assert not allowed(roles["ObservationRole"], "dynamodb:Query", index, {**correlation, "dynamodb:LeadingKeys": ["reserved"]})
    for statements in roles.values():
        assert allowed(statements, "s3:GetObjectVersion", "arn:aws:s3:::aigp-np-console-manifests/approved-platform/onboarding/a.json")
        assert not allowed(statements, "dynamodb:Scan", table, ledger)


def test_observation_outbox_schedule_targets_the_observation_sweeper():
    loader = type("Loader", (yaml.SafeLoader,), {})
    loader.add_multi_constructor("!", lambda _loader, suffix, node: {suffix: _loader.construct_scalar(node)})
    resources = yaml.load((ROOT / "apps/console/infra/templates/shared-interceptors.yaml").read_text(),
                          Loader=loader)["Resources"]
    target = resources["ObservationOutboxSchedule"]["Properties"]["Targets"][0]
    assert target["Arn"] == {"Ref": "ObservationAlias"}
    assert json.loads(target["Input"]) == {"operation": "sweep-observation-outbox", "limit": 100}
    permission = resources["ObservationOutboxPermission"]["Properties"]
    assert permission["SourceArn"] == {"GetAtt": "ObservationOutboxSchedule.Arn"}


def test_every_shared_interceptor_function_can_read_the_gateway_control_plane():
    # Every handler goes through configured_host() -> override_reader.configured_readers().
    loader = type("Loader", (yaml.SafeLoader,), {})
    loader.add_multi_constructor("!", lambda _loader, suffix, node: {suffix: _loader.construct_scalar(node)})
    resources = yaml.load((ROOT / "apps/console/infra/templates/shared-interceptors.yaml").read_text(),
                          Loader=loader)["Resources"]
    functions = {name: r["Properties"] for name, r in resources.items() if r["Type"] == "AWS::Lambda::Function"}
    assert {"RequestFunction", "ResponseFunction", "ReconcileFunction", "ObservationFunction"} <= functions.keys()
    for name, properties in functions.items():
        variables = properties["Environment"]["Variables"]
        assert {"AIGP_GATEWAY_APPCONFIG_APPLICATION", "AIGP_GATEWAY_HEAD_ENVIRONMENT", "AIGP_GATEWAY_HEAD_PROFILE",
                "AIGP_GATEWAY_OVERRIDES_ENVIRONMENT", "AIGP_GATEWAY_OVERRIDES_PROFILE"} <= variables.keys(), name
        role = resources[properties["Role"]["GetAtt"].removesuffix(".Arn")]["Properties"]
        assert "GatewayControlRead" in {policy["PolicyName"] for policy in role["Policies"]}, name
