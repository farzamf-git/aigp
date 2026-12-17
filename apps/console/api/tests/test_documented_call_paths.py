"""DR31: every AWS call of the listed components is on an AWS-documented call path of its role, and every documented
action is granted by the IAM catalog or listed as a gap (apps/console/infra/iam-catalog/documented-call-paths.yaml).

Grep-based on purpose: a ``.<operation>(`` call whose name is an operation of a service the component uses (botocore's
service model) counts as that AWS call, whatever object it is made on.
"""
import fnmatch
import importlib.util
import re
from pathlib import Path

import botocore.session
import yaml
from botocore import xform_name

ROOT = Path(__file__).resolve().parents[4]
CATALOG = ROOT / "apps/console/infra/iam-catalog"
PATHS = yaml.safe_load((CATALOG / "documented-call-paths.yaml").read_text())
IAM_PREFIX = {"appconfigdata": "appconfig", "stepfunctions": "states", "cloudcontrol": "cloudformation",
              "bedrock-agent": "bedrock", "bedrock-agent-runtime": "bedrock", "bedrock-runtime": "bedrock",
              "bedrock-agentcore-control": "bedrock-agentcore"}
# Calls IAM authorizes as other actions: any one of them documented covers the call.
AUTHORIZED_AS = {"s3:GetObject": {"s3:GetObject", "s3:GetObjectVersion"},
                 "dynamodb:TransactWriteItems": {"dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem",
                                                 "dynamodb:ConditionCheckItem"},
                 "dynamodb:TransactGetItems": {"dynamodb:GetItem"}, "dynamodb:BatchGetItem": {"dynamodb:GetItem"},
                 "dynamodb:BatchWriteItem": {"dynamodb:PutItem", "dynamodb:DeleteItem"}}


def aws_calls(files, services) -> dict[str, set[str]]:
    """IAM action of each AWS call in ``files`` -> the 'file:line' places that make it."""
    session, operations = botocore.session.get_session(), {}
    for service in services:
        for name in session.get_service_model(service).operation_names:
            operations.setdefault(xform_name(name), set()).add(f"{IAM_PREFIX.get(service, service)}:{name}")
    found = {}
    for file in files:
        for number, line in enumerate(Path(file).read_text(encoding="utf-8").splitlines(), 1):
            for match in re.finditer(r"\.([a-z][a-z0-9_]*)\(", line):
                for action in operations.get(match.group(1), ()):
                    found.setdefault(action, set()).add(f"{Path(file).name}:{number}")
    return found


def documented(roles) -> set[str]:
    return {action for path in PATHS["paths"] if {path["role"], *path.get("also_roles", ())} & set(roles)
            for group in path["actions"].values() for action in group}


def undocumented(component, root=ROOT) -> dict[str, set[str]]:
    known = documented(component["roles"])
    calls = aws_calls([root / file for file in component["files"]], component["services"])
    return {action: places for action, places in calls.items() if not AUTHORIZED_AS.get(action, {action}) & known}


def granted(role_id: str) -> set[str]:
    """The catalog role's actions, with the IAM deploy tools synthesize for it (aigp-iam.yaml synthesized)."""
    catalog = yaml.safe_load((CATALOG / "aigp-iam.yaml").read_text())
    harness = yaml.safe_load((ROOT / "blueprints/delivery/iam/manifests/harness-permissions.yaml").read_text())
    refs = {item["ref"]: set(item.get("actions") or ()) for item in
            [*catalog["requirements"], *(harness.get("requirements") or ())]}
    (role,) = [item for item in catalog["roles"] if item["id"] == role_id]
    names = [*role["requirements"], *(ref for item in catalog.get("synthesized") or () if role_id in item["roles"]
                                      for ref in item["requirements"])]
    return set().union(*(refs.get(name, set()) for name in names))


def test_every_aws_call_of_a_listed_component_is_on_a_documented_path_of_its_role():
    missing = {component["id"]: undocumented(component) for component in PATHS["components"]}
    assert not {key: value for key, value in missing.items() if value}, missing


def test_a_call_with_no_documented_path_fails(tmp_path):
    (tmp_path / "new_route.py").write_text("client.put_object(Bucket=b, Key=k)\nclient.delete_bucket(Bucket=b)\n")
    component = {"roles": ["console.ConsoleApiRole"], "services": ["s3"], "files": ["new_route.py"]}
    assert undocumented(component, root=tmp_path) == {"s3:DeleteBucket": {"new_route.py:2"}}


def test_every_documented_action_is_granted_or_listed_as_a_gap():
    for path in PATHS["paths"]:
        actions = {action for group in path["actions"].values() for action in group}
        gaps = set(path.get("gaps") or {})
        for role in [path["role"], *path.get("also_roles", ())]:
            assert actions - granted(role) <= gaps, (path["id"], role, sorted(actions - granted(role) - gaps))
            assert not gaps & granted(role), (path["id"], role, "a listed gap is granted now: drop it")


def test_every_path_names_a_catalog_role_an_aws_page_and_resources_for_its_own_groups():
    roles = {item["id"] for item in yaml.safe_load((CATALOG / "aigp-iam.yaml").read_text())["roles"]}
    for path in PATHS["paths"]:
        assert {path["role"], *path.get("also_roles", ())} <= roles, path["id"]
        assert all(url.startswith("https://docs.aws.amazon.com/") for url in [path["doc"], *path.get("docs", ())])
        assert set(path.get("resources") or {}) <= set(path["actions"]), path["id"]
    for component in PATHS["components"]:
        assert set(component["roles"]) <= roles and all((ROOT / file).is_file() for file in component["files"])


def test_the_policy_session_grant_is_the_documented_one_without_the_oauth_condition():
    # policy-permissions.html "IAM permissions for temporal policies": the WAT mint needs it on any Gateway with an
    # engine, not only with an OAuth Runtime target (rendered() has no RuntimeTargetCredentialProviderArn).
    from apps.console.api.tests.test_shared_gateway_kms import ACCOUNT, GATEWAY, REGION, rendered

    (path,) = [item for item in PATHS["paths"] if item["id"] == "gateway.policy-evaluation"]
    fill = {"partition": "aws", "region": REGION, "account": ACCOUNT,
            "output:gateway_foundation.GatewayId": GATEWAY.rsplit("/", 1)[1]}
    documented = [re.sub(r"\{([^}]+)\}", lambda match: fill[match[1]], item)
                  for item in path["resources"]["workload-identity"]]
    assert documented[1].endswith("/workload-identity/aigp-shared-gateway-ab123*")
    for stage in ("pinned", "final"):
        (statement,) = [item for item in rendered(stage) if item.get("Sid") == "PolicySessionWorkloadIdentity"]
        assert statement == {"Sid": "PolicySessionWorkloadIdentity", "Effect": "Allow",
                             "Action": ["bedrock-agentcore:GetWorkloadAccessToken"], "Resource": documented}
        assert not [item for item in rendered(stage) if item.get("Sid", "").startswith("RuntimeTarget")]
    assert not [item for item in rendered("bootstrap") if item.get("Sid") == "PolicySessionWorkloadIdentity"]


CONSOLE_TEMPLATE = ROOT / "apps/console/infra/templates/console.yaml"


def _template_arn(node, resources) -> str | None:
    """A console.yaml Resource as an fnmatch pattern; parameters and other unknowns become <Name>."""
    def arn_of(logical: str) -> str:
        kind = resources.get(logical, {}).get("Type")
        return {"AWS::S3::Bucket": f"arn:aws:s3:::<{logical}>",
                "AWS::DynamoDB::Table": f"arn:aws:dynamodb:REGION:ACCOUNT:table/<{logical}>"}.get(kind, f"<{logical}.Arn>")
    fixed = {"AWS::Partition": "aws", "AWS::Region": "REGION", "AWS::AccountId": "ACCOUNT"}
    if isinstance(node, str):
        return node
    if isinstance(node, dict) and "Ref" in node:
        return fixed.get(node["Ref"], f"<{node['Ref']}>")
    if isinstance(node, dict) and "Fn::GetAtt" in node:
        target = node["Fn::GetAtt"]
        logical, attribute = target if isinstance(target, list) else target.split(".", 1)
        return arn_of(logical) if attribute == "Arn" else None
    if isinstance(node, dict) and isinstance(node.get("Fn::Sub"), str):
        return re.sub(r"\$\{([^}]+)\}", lambda m: fixed.get(m[1]) or (arn_of(m[1][:-4]) if m[1].endswith(".Arn")
                                                                       else f"<{m[1]}>"), node["Fn::Sub"])
    return None


def test_console_template_grants_every_documented_console_api_action_on_its_resource():
    """The static twin of the live documented-paths hop (wiring_preflight.hop_documented_paths), run on console.yaml as
    host.py plans it, before any deploy: np 2026-11-14 found GetObjectVersion and DeleteItem only after the deploy, because the catalog
    test above checks actions per role, not per resource. Every Fn::If branch counts. A statement with a Null
    condition does not: the live simulation sends no request context, so it denies there.
    shortcut: only resources in console.yaml outputs are checked; other stacks' ARNs and {pool} stay with the live hop."""
    from agentic_harness_delivery.iam.manifest.compiler import (
        _load_cloudformation,
        cloudformation_role_statements,
    )

    spec = importlib.util.spec_from_file_location("paths_iam_render", ROOT / "apps/console/infra/tools/iam_render.py")
    render = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(render)
    template = render.rendered(CONSOLE_TEMPLATE, load=_load_cloudformation)  # as host.py plans it (T3.1)
    resources, outputs = template["Resources"], template.get("Outputs", {})
    statements = [item for item in cloudformation_role_statements(resources)["ConsoleApiRole"]
                  if item.get("Effect", "Allow") == "Allow" and "Null" not in (item.get("Condition") or {})]

    def fill(match: re.Match) -> str:
        name = match[1]
        if name in ("partition", "region", "account"):
            return {"partition": "aws", "region": "REGION", "account": "ACCOUNT"}[name]
        if name.startswith("output:console."):
            return _template_arn(outputs[name.split(".", 1)[1]]["Value"], resources) or "?"
        return "?"

    missing, checked = [], 0
    for path in PATHS["paths"]:
        if path["role"] != "console.ConsoleApiRole":
            continue
        for group, templates in (path.get("resources") or {}).items():
            for arn in (re.sub(r"\{([^}]+)\}", fill, item) for item in templates):
                if "?" in arn:
                    continue
                for action in path["actions"][group]:
                    checked += 1
                    if not any(
                        any(fnmatch.fnmatchcase(action, granted) for granted in _as_list(item.get("Action")))
                        and any(pattern and fnmatch.fnmatchcase(arn, pattern)
                                for pattern in (_template_arn(node, resources) for node in _as_list(item.get("Resource"))))
                        for item in statements):
                        missing.append(f"{path['id']}: {action} on {arn}")
    assert checked >= 6, checked  # the bundle objects, signing key and state table are checked
    assert not missing, missing


def _as_list(value) -> list:
    return value if isinstance(value, list) else [value]
