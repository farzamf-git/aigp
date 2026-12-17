"""AIGP IAM and KMS catalog gate (docs/aigp-iam-kms-model.md, phase 1).

Every template role must be in the IAM catalog, every Allow action must trace to one of the role's
requirement refs, and every requirement must be used (agentic-iam compiler; for a role rendered from its grants
file the renderer refuses both, tools/iam_render.py). Templates are read as host.py plans them. Every kms:* action a role
holds on a key must have a KMS access-matrix row for that role, and every role row must be used.
Known gaps are pinned in findings-baseline.yaml: a new gap fails, and a closed gap fails until its
baseline row is removed (ratchet). Hermetic: no AWS calls.
"""

from __future__ import annotations

import ast
import fnmatch
import importlib.util
import re
import tomllib
from pathlib import Path
from typing import Any

import yaml

from agentic_harness_delivery.iam.manifest.compiler import (
    _branches,
    _load_cloudformation,
    cloudformation_role_statements,
    compiled_manifest_document,
    statement_actions,
)
from agentic_harness_delivery.iam.manifest.loader import load_iam_manifest

ROOT = Path(__file__).resolve().parents[2]
INFRA = ROOT / "apps/console/infra"
CATALOG = INFRA / "iam-catalog/aigp-iam.yaml"
BASELINE = INFRA / "iam-catalog/findings-baseline.yaml"
MATRIX = INFRA / "kms-access-matrix"
REQUIREMENTS = ROOT / "blueprints/delivery/iam/manifests/harness-permissions.yaml"
LIVE_CHECK_ACTIONS = INFRA / "iam-catalog/live-check-actions.yaml"
# What SAM expands to in console.yaml (the transform runs in CloudFormation, under the caller's credentials).
SAM_TYPES = {
    "AWS::Serverless::Function": ("AWS::Lambda::Function", "AWS::IAM::Role", "AWS::Lambda::Permission"),
    "AWS::Serverless::HttpApi": ("AWS::ApiGatewayV2::Api", "AWS::ApiGatewayV2::Stage", "AWS::ApiGatewayV2::Route",
                                 "AWS::ApiGatewayV2::Integration", "AWS::ApiGatewayV2::Authorizer"),
}
SUB_TOKEN = re.compile(r"\$\{([A-Za-z0-9:.]+)\}")


def _render():
    spec = importlib.util.spec_from_file_location("catalog_iam_render", INFRA / "tools/iam_render.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _templates() -> dict[str, dict[str, Any]]:
    """Every template as host.py plans it (roles with a grants file rendered from the catalog)."""
    render = _render()
    return {
        path.stem: render.rendered(path, load=_load_cloudformation).get("Resources", {})
        for path in sorted((INFRA / "templates").glob("*.yaml"))
    }


def _rendered_roles() -> set[str]:
    """definition_source of each rendered role: the renderer refuses an untraced action or an unused requirement for
    them, so the compiler's trace of the raw template (which has no policy documents for them) does not apply."""
    render, catalog = _render(), yaml.safe_load(CATALOG.read_text(encoding="utf-8"))
    ids = {_load_cloudformation(path)["role"] for path in render.GRANTS.glob("*.yaml")}
    return {role["definition_source"] for role in catalog["roles"] if role["id"] in ids}


def _matrix_rows() -> dict[str, list[dict[str, Any]]]:
    rows: dict[str, list[dict[str, Any]]] = {}
    for path in sorted(MATRIX.glob("*.yaml")):
        rows[path.stem] = yaml.safe_load(path.read_text(encoding="utf-8"))["rows"]
    for path in sorted((MATRIX / "external").glob("*.yaml")):
        body = yaml.safe_load(path.read_text(encoding="utf-8"))
        rows.setdefault(f"external:{body['key']}", []).extend(body["rows"])
    return rows


def _tag_bound_keys(condition: Any, tags: dict[str, Any]) -> set[str]:
    """Key classes bound by tag (references/parameters.yaml tags): the key ARN cannot exist before the create."""

    equals = condition.get("StringEquals", {}) if isinstance(condition, dict) else {}
    for name, keys in tags.items():
        tag, value = name.split("=", 1)
        if any(equals.get(f"aws:{kind}/{tag}") == value for kind in ("ResourceTag", "RequestTag")):
            return {keys} if isinstance(keys, str) else set(keys)
    return set()


def _aws_managed(condition: Any, pattern: str | None) -> bool:
    """A statement bound to AWS managed keys by alias (references aws_managed_aliases): AWS owns their policies."""

    like = condition.get("ForAnyValue:StringLike", {}) if isinstance(condition, dict) else {}
    return pattern is not None and like.get("kms:ResourceAliases") in (pattern, [pattern])


def _key_ids(resource: Any, template: str, resources: dict[str, Any], refs: dict, *,
             condition: Any = None, tags: dict[str, Any] | None = None, aws_managed: str | None = None) -> set[str]:
    """Resolve a statement Resource to matrix key ids; wildcard/unresolved/no-matrix are markers."""

    found: set[str] = set()
    bound = _tag_bound_keys(condition, tags or {})
    for value in _branches(resource):
        text = value.get("Fn::Sub", "") if isinstance(value, dict) else ""
        text = text if isinstance(text, str) else text[0]
        if bound and (value == "*" or text.endswith(":key/*")):
            found.update(bound)
            continue
        if value == "*" and _aws_managed(condition, aws_managed):
            continue
        if ":alias/" in text and "*" not in text:
            continue  # one exact alias; the key half of an alias call is granted (and checked) on the key
        if value == "*":
            found.add("wildcard")
        elif isinstance(value, dict) and "Fn::GetAtt" in value:
            target = value["Fn::GetAtt"]
            name = target[0] if isinstance(target, list) else str(target).split(".")[0]
            found.add(f"{template}.{name}" if name in resources else "unresolved")
        elif isinstance(value, dict) and "Ref" in value:
            found.add(_parameter_key(value["Ref"], refs))
        elif isinstance(value, dict) and "Fn::Sub" in value:
            text = value["Fn::Sub"] if isinstance(value["Fn::Sub"], str) else value["Fn::Sub"][0]
            names = [token.split(".")[0] for token in SUB_TOKEN.findall(text)]
            keys = [f"{template}.{n}" for n in names if resources.get(n, {}).get("Type") == "AWS::KMS::Key"]
            params = [_parameter_key(n, refs) for n in names if n in refs]
            found.update(keys or params or ["wildcard" if text.endswith("*") else "unresolved"])
        else:
            found.add("unresolved")
    return found


def _parameter_key(name: str, refs: dict) -> str:
    if name not in refs:
        return "unresolved"
    return refs[name] or f"no-matrix:{name}"


def _row_names_role(row: dict[str, Any], logical_id: str, role_name: Any) -> bool:
    principal = row.get("principal")
    if principal == logical_id:
        return True
    aws = principal.get("AWS") if isinstance(principal, dict) else None
    if aws == {"Fn::GetAtt": [logical_id, "Arn"]} or aws == {"Fn::GetAtt": f"{logical_id}.Arn"}:
        return True
    text = aws.get("Fn::Sub") if isinstance(aws, dict) else None
    return isinstance(role_name, str) and isinstance(text, str) and text.endswith(f":role/{role_name}")


INVENTORY = "external:KeyInventory"


def _inventory_read(rows: dict[str, list[dict]], logical_id: str, role_name: Any, actions: list[str]) -> bool:
    mine = [row for row in rows.get(INVENTORY, []) if _row_names_role(row, logical_id, role_name)]
    return all(any(fnmatch.fnmatchcase(action, op) for row in mine for op in row["operations"]) for action in actions)


def kms_findings(templates: dict[str, dict[str, Any]], rows: dict[str, list[dict]], refs: dict,
                 tags: dict[str, Any] | None = None, *, aws_managed: str | None = None,
                 resourceless: tuple[str, ...] = ()) -> list[str]:
    findings: list[str] = []
    used_rows: set[tuple[str, int]] = set()
    for template, resources in templates.items():
        for logical_id, statements in cloudformation_role_statements(resources).items():
            role_name = resources[logical_id].get("Properties", {}).get("RoleName")
            role = f"{template}#{logical_id}"
            for statement in statements:
                actions = [a for a in statement_actions(statement) if a.startswith("kms:") and a not in resourceless]
                if not actions or statement.get("Effect", "Allow") != "Allow":
                    continue
                for key in sorted(_key_ids(statement.get("Resource"), template, resources, refs,
                                           condition=statement.get("Condition"), tags=tags,
                                           aws_managed=aws_managed)):
                    if key == "wildcard" and _inventory_read(rows, logical_id, role_name, actions):
                        key = INVENTORY  # key/* metadata reads of the key inventory (external/key-inventory.yaml)
                    if key not in rows:
                        findings.append(f"kms-key-without-matrix:{role}:{key}:{','.join(sorted(actions))}")
                        continue
                    mine = [
                        (index, row)
                        for index, row in enumerate(rows[key])
                        if _row_names_role(row, logical_id, role_name)
                    ]
                    for action in sorted(actions):
                        hits = [
                            index
                            for index, row in mine
                            if any(fnmatch.fnmatchcase(action, op) for op in row["operations"])
                        ]
                        used_rows.update((key, index) for index in hits)
                        if not hits:
                            findings.append(f"kms-no-matrix-row:{role}:{key}:{action}")
    role_ids = {
        name
        for resources in templates.values()
        for name, body in resources.items()
        if body.get("Type") == "AWS::IAM::Role"
    }
    for key, key_rows in rows.items():
        for index, row in enumerate(key_rows):
            principal = row.get("principal")
            if isinstance(principal, str) and principal in role_ids and (key, index) not in used_rows:
                findings.append(f"kms-unused-matrix-row:{key}:{principal}:{row.get('sid', index)}")
    return findings


def synthesized_findings(catalog: dict[str, Any], requirement_actions: dict[str, set[str]]) -> list[str]:
    """IAM that tools add at deploy time must trace to the catalog too (no ad-hoc statements)."""

    findings: list[str] = []
    for entry in catalog.get("synthesized", []):
        path, function = entry["source"].split("::")
        tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
        node = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == function)
        condition_keys = {id(k) for d in ast.walk(node) if isinstance(d, ast.Dict) for k in d.keys}
        literals = {
            n.value
            for n in ast.walk(node)
            if isinstance(n, ast.Constant)
            and id(n) not in condition_keys
            and isinstance(n.value, str)
            and re.fullmatch(r"[a-z0-9-]+:[A-Z][A-Za-z0-9*]*", n.value)
        }
        allowed = set().union(*(requirement_actions[ref] for ref in entry["requirements"]))
        findings.extend(
            f"synthesized-unowned-action:{entry['id']}:{action}"
            for action in sorted(literals - allowed)
        )
        findings.extend(f"synthesized-gap:{entry['id']}:{gap}" for gap in entry.get("known_gaps", []))
    return findings


def hygiene_findings(templates: dict[str, dict[str, Any]]) -> list[str]:
    findings: list[str] = []
    for template, resources in templates.items():
        for logical_id, statements in cloudformation_role_statements(resources).items():
            role = f"{template}#{logical_id}"
            allowed = [s for s in statements if s.get("Effect", "Allow") == "Allow"]
            if not allowed:
                findings.append(f"role-without-permissions:{role}")
            for statement in allowed:
                for action in statement_actions(statement):
                    if "*" in action:
                        findings.append(f"wildcard-action:{role}:{action}")
                    if action == "iam:PassRole" and "iam:PassedToService" not in str(statement.get("Condition")):
                        findings.append(f"passrole-without-passed-to-service:{role}")
                if "NotAction" in statement:
                    findings.append(f"notaction-allow:{role}:{statement.get('Sid', '')}")
    return findings


# A CloudFormation service role must undo what it creates, or a failed create ends ROLLBACK_FAILED (np hook-up
# attempt 4). Each grant pattern names its undo; kms:CreateGrant is the service's own grant, never a stack resource.
ROLLBACK_UNDO = (
    (re.compile(r"^kms:CreateKey$"), "kms:ScheduleKeyDeletion"),
    (re.compile(r"^kms:CreateGrant$"), None),
    # The account's default Token Vault: the credential provider's create handler ensures it exists; it is shared
    # account state that no stack owns, so a rollback leaves it (there is no per-stack delete).
    (re.compile(r"^bedrock-agentcore:CreateTokenVault$"), None),
    # No bedrock:DeleteGuardrailVersion exists: the GuardrailVersion delete handler calls DeleteGuardrail
    # (manifests/deploy-time/AWS.Bedrock.GuardrailVersion.yaml).
    (re.compile(r"^bedrock:CreateGuardrailVersion$"), "bedrock:DeleteGuardrail"),
    (re.compile(r"^ssm:AddTagsToResource$"), "ssm:RemoveTagsFromResource"),
    (re.compile(r"^([a-z0-9-]+):Create(.+)$"), r"\1:Delete\2"),
    (re.compile(r"^([a-z0-9-]+):Attach(.+)$"), r"\1:Detach\2"),
    (re.compile(r"^([a-z0-9-]+):Add(.+)$"), r"\1:Remove\2"),
    (re.compile(r"^([a-z0-9-]+):Tag(.+)$"), r"\1:Untag\2"),
    (re.compile(r"^iam:PutRolePolicy$"), "iam:DeleteRolePolicy"),
)
UNDO_VERBS = re.compile(r"^[a-z0-9-]+:(Delete|Detach|Remove|Untag|ScheduleKeyDeletion)")


def _assumed_by_cloudformation(body: dict[str, Any]) -> bool:
    return "cloudformation.amazonaws.com" in str(body.get("Properties", {}).get("AssumeRolePolicyDocument"))


def rollback_findings(templates: dict[str, dict[str, Any]]) -> list[str]:
    """CloudFormation service roles: every create has its delete, and no delete waits on a boundary condition."""

    findings: list[str] = []
    for template, resources in templates.items():
        for logical_id, statements in cloudformation_role_statements(resources).items():
            if not _assumed_by_cloudformation(resources[logical_id]):
                continue
            role = f"{template}#{logical_id}"
            allowed = [s for s in statements if s.get("Effect", "Allow") == "Allow"]
            granted = {action for statement in allowed for action in statement_actions(statement)}
            for action in sorted(granted):
                for pattern, undo in ROLLBACK_UNDO:
                    if pattern.match(action):
                        if undo is not None and pattern.sub(undo, action) not in granted:
                            findings.append(f"create-without-delete:{role}:{action}")
                        break
            for statement in allowed:
                if "iam:PermissionsBoundary" in str(statement.get("Condition")):
                    findings.extend(
                        f"delete-behind-boundary-condition:{role}:{action}"
                        for action in statement_actions(statement)
                        if UNDO_VERBS.match(action)
                    )
    return findings


def all_findings() -> list[str]:
    catalog = yaml.safe_load(CATALOG.read_text(encoding="utf-8"))
    manifest = load_iam_manifest(REQUIREMENTS, CATALOG)
    compiled = compiled_manifest_document(manifest, (), source_root=ROOT, application_name="aigp")
    templates = _templates()
    references = yaml.safe_load((MATRIX / "references/parameters.yaml").read_text(encoding="utf-8"))
    refs, tags = references["parameters"], references.get("tags", {})
    requirement_actions = {item.ref: set(item.actions) for item in manifest.requirements}
    rendered = _rendered_roles()
    traced = [item for item in compiled["audit_findings"]
              if not (item.startswith(("unowned-action:", "unused-requirement:"))
                      and item.split(":", 2)[1] in rendered)]
    return sorted(
        set(
            traced
            + kms_findings(templates, _matrix_rows(), refs, tags,
                           aws_managed=references.get("aws_managed_aliases"),
                           resourceless=tuple(references.get("resourceless_actions", ())))
            + synthesized_findings(catalog, requirement_actions)
            + hygiene_findings(templates)
            + rollback_findings(templates)
        )
    )


def test_catalog_roles_have_known_parts_and_personas():
    catalog = yaml.safe_load(CATALOG.read_text(encoding="utf-8"))
    parts, personas = set(catalog["parts"]), set(catalog["personas"])
    for role in catalog["roles"]:
        assert role["part"] in parts, role["id"]
        assert set(role["personas"]) <= personas, role["id"]
    for ref in (item["ref"] for item in catalog["requirements"]):
        assert ref.split(".")[1] in parts, ref


def test_templates_trace_to_the_catalog_and_kms_matrix_with_only_baselined_gaps():
    baseline = yaml.safe_load(BASELINE.read_text(encoding="utf-8"))
    pinned = {finding for item in baseline["findings"] for finding in item["matches"]}
    current = set(all_findings())
    assert sorted(current - pinned) == [], "new IAM/KMS gap: add it to the catalog or matrix, not the baseline"
    assert sorted(pinned - current) == [], "gap closed: remove its row from findings-baseline.yaml"


def test_an_untraceable_statement_and_a_kms_use_without_a_row_fail():
    resources = {
        "Key": {"Type": "AWS::KMS::Key"},
        "Role": {
            "Type": "AWS::IAM::Role",
            "Properties": {
                "Policies": [
                    {"Fn::If": ["C", {"PolicyName": "P", "PolicyDocument": {"Statement": [
                        {"Effect": "Allow", "Action": ["kms:Decrypt"], "Resource": {"Fn::GetAtt": "Key.Arn"}},
                    ]}}, {"Ref": "AWS::NoValue"}]}
                ]
            },
        },
    }
    rows = {"t.Key": [{"principal": "Role", "operations": ["kms:Encrypt"]}]}
    assert kms_findings({"t": resources}, rows, {}) == [
        "kms-no-matrix-row:t#Role:t.Key:kms:Decrypt",
        "kms-unused-matrix-row:t.Key:Role:0",
    ]
    rows["t.Key"][0]["operations"] = ["kms:Decrypt"]
    assert kms_findings({"t": resources}, rows, {}) == []


def test_a_tag_bound_key_statement_resolves_to_its_key_class_only_with_the_tag():
    def role(condition):
        statement = {"Effect": "Allow", "Action": ["kms:PutKeyPolicy"], "Resource": {"Fn::Sub": "arn:${AWS::Partition}:kms:r:a:key/*"}}
        return {"Role": {"Type": "AWS::IAM::Role", "Properties": {"Policies": [{"PolicyName": "P", "PolicyDocument": {
            "Statement": [dict(statement, **({"Condition": condition} if condition else {}))]}}]}}}

    tags = {"aigp:component=use-case-key": "u.Key"}
    rows = {"u.Key": [{"principal": "Role", "operations": ["kms:PutKeyPolicy"]}]}
    bound = {"StringEquals": {"aws:ResourceTag/aigp:component": "use-case-key"}}
    assert kms_findings({"t": role(bound)}, rows, {}, tags) == []
    assert kms_findings({"t": role(None)}, rows, {}, tags) == [
        "kms-key-without-matrix:t#Role:wildcard:kms:PutKeyPolicy", "kms-unused-matrix-row:u.Key:Role:0"]
    other = {"StringEquals": {"aws:ResourceTag/aigp:component": "something-else"}}
    assert kms_findings({"t": role(other)}, rows, {}, tags)[0].startswith("kms-key-without-matrix:")


def test_one_tag_binds_every_key_class_it_names_and_aliases_lists_and_aws_managed_keys_name_no_key():
    def role(*statements):
        return {"Role": {"Type": "AWS::IAM::Role", "Properties": {"Policies": [{"PolicyName": "P", "PolicyDocument": {
            "Statement": [{"Effect": "Allow", **item} for item in statements]}}]}}}

    tags = {"aigp:capability=console": ["c.A", "c.B"]}
    rows = {"c.A": [{"principal": "Role", "operations": ["kms:Decrypt"]}], "c.B": [{"principal": "Role", "operations": []}]}
    bound = {"Action": ["kms:Decrypt"], "Resource": "*", "Condition": {"StringEquals": {"aws:RequestTag/aigp:capability": "console"}}}
    assert kms_findings({"t": role(bound)}, rows, {}, tags) == [
        "kms-no-matrix-row:t#Role:c.B:kms:Decrypt", "kms-unused-matrix-row:c.B:Role:0"]
    alias = {"Action": ["kms:CreateAlias"], "Resource": {"Fn::Sub": "arn:${AWS::Partition}:kms:r:a:alias/one"}}
    aliases = {"Action": ["kms:CreateAlias"], "Resource": {"Fn::Sub": "arn:${AWS::Partition}:kms:r:a:alias/*"}}
    lists = {"Action": ["kms:ListKeys"], "Resource": "*"}
    managed = {"Action": ["kms:Decrypt"], "Resource": "*",
               "Condition": {"ForAnyValue:StringLike": {"kms:ResourceAliases": "alias/aws/*"}}}
    assert kms_findings({"t": role(alias, lists, managed)}, {}, {}, aws_managed="alias/aws/*",
                        resourceless=("kms:ListKeys",)) == []
    assert kms_findings({"t": role(aliases, lists, managed)}, {}, {}) == [
        "kms-key-without-matrix:t#Role:wildcard:kms:CreateAlias", "kms-key-without-matrix:t#Role:wildcard:kms:ListKeys",
        "kms-key-without-matrix:t#Role:wildcard:kms:Decrypt"]


def test_a_create_without_its_delete_or_a_delete_behind_the_boundary_condition_fails():
    def role(*statements):
        return {"Role": {"Type": "AWS::IAM::Role", "Properties": {
            "AssumeRolePolicyDocument": {"Statement": [{"Principal": {"Service": "cloudformation.amazonaws.com"}}]},
            "Policies": [{"PolicyName": "P", "PolicyDocument": {"Statement": list(statements)}}]}}}

    boundary = {"StringEquals": {"iam:PermissionsBoundary": "b"}}
    attempt_4 = role({"Effect": "Allow", "Action": ["iam:CreateRole", "iam:DeleteRolePolicy"], "Resource": "*",
                      "Condition": boundary},
                     {"Effect": "Allow", "Action": ["kms:CreateKey", "kms:CreateGrant", "s3vectors:TagResource"],
                      "Resource": "*"})
    assert rollback_findings({"t": attempt_4}) == [
        "create-without-delete:t#Role:iam:CreateRole",
        "create-without-delete:t#Role:kms:CreateKey",
        "create-without-delete:t#Role:s3vectors:TagResource",
        "delete-behind-boundary-condition:t#Role:iam:DeleteRolePolicy",
    ]
    fixed = role({"Effect": "Allow", "Action": ["iam:CreateRole"], "Resource": "*", "Condition": boundary},
                 {"Effect": "Allow", "Action": ["iam:DeleteRole", "iam:DeleteRolePolicy", "kms:CreateKey",
                                                "kms:ScheduleKeyDeletion", "s3vectors:TagResource",
                                                "s3vectors:UntagResource"], "Resource": "*"})
    assert rollback_findings({"t": fixed}) == []


def _live_check_deployed_types() -> set[str]:
    """Resource types of every stack aigp-np-live-check deploys with its own credentials (no RoleARN)."""

    config = tomllib.loads((INFRA / "config/np.toml").read_text(encoding="utf-8"))
    # T10.2: an owner step the owner alone deploys (no role catalog, T4.1) is not this role's (np-gateway-key is listed above).
    steps = [step for step in config["stack_steps"].values() if not step.get("role_from")
             and step.get("executor") != "owner"]
    names = {"console", "np-gateway-key"} | {
        Path(step["template"]).stem for step in steps if step["template"].startswith("apps/")}
    types = {"AWS::S3::Bucket"}  # host.py bootstrap(): the <console>-artifacts stack; the kit source-bucket stack
    if any(step.get("use_case_rate_limits") for step in steps):
        types.add("AWS::BedrockAgentCore::GatewayRateLimit")  # host.py use_case_rate_limit adds it to the template
    for name in names:
        for body in _load_cloudformation(INFRA / f"templates/{name}.yaml")["Resources"].values():
            types.update(SAM_TYPES.get(body["Type"], (body["Type"],)))
    return types


def test_the_live_check_role_allows_exactly_its_traced_actions():
    """IAM-2: no NotAction and no wildcard; every action traces to a handler, CloudTrail or a call site, and back."""

    evidence = yaml.safe_load(LIVE_CHECK_ACTIONS.read_text(encoding="utf-8"))
    types = _live_check_deployed_types()
    assert sorted(types - set(evidence["resource_types"])) == [], "add the new type's handler permissions"
    assert sorted(set(evidence["resource_types"]) - types) == [], "remove the stale type"
    # IAM service prefixes are case-insensitive; the registry spells some in capitals (CloudTrail:).
    required = {f"{a.split(':', 1)[0].lower()}:{a.split(':', 1)[1]}"
                for t in types for a in evidence["resource_types"][t] if a not in evidence["excluded"]}
    required |= set(evidence["observed"]) | set(evidence["observed_through_cloudformation"]) | set(evidence["call_sites"])
    required |= set(evidence["scratch_tests"])
    statements = cloudformation_role_statements(_templates()["np-live-check-role"])["LiveCheckRole"]
    allowed = [s for s in statements if s.get("Effect", "Allow") == "Allow"]
    assert all("NotAction" not in s for s in allowed)
    granted = {action for statement in allowed for action in statement_actions(statement)}
    assert sorted(required - granted) == []
    manifest = load_iam_manifest(REQUIREMENTS, CATALOG)
    role = next(r for r in yaml.safe_load(CATALOG.read_text(encoding="utf-8"))["roles"]
                if r["id"] == "np-live-check-role.LiveCheckRole")
    harness = {a for item in manifest.requirements if item.ref in role["requirements"] and item.ref.startswith("harness.")
               for a in item.actions}
    # Policy simulation, persona sessions, the budget backstop policy tags (runbook step 13).
    own = {"iam:SimulateCustomPolicy", "sts:AssumeRole", "sts:TagSession", "iam:TagPolicy"}
    assert sorted(granted - required - harness - own) == []
