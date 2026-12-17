"""F1.1: every key policy is rendered from its KMS access matrix file."""

from __future__ import annotations

import importlib.util
import json
import re
import runpy
import sys
from pathlib import Path

import pytest
import yaml
from cfnlint.decode import decode

ROOT = Path(__file__).resolve().parents[2]
INFRA = ROOT / "apps/console/infra"
MATRIX = INFRA / "kms-access-matrix"
# cloudtrail_invoked_by: the names CloudTrail gives a service caller (np_acceptance kms check); never rendered.
ROW_FIELDS = {"sid", "effect", "note", "principal", "path_kind", "operations", "conditions", "evidence", "per_stage",
              "cloudtrail_invoked_by"}
STAGE_PREFIX = "${StageResourcePrefix}"
_SPEC = importlib.util.spec_from_file_location("kms_matrix_iam_render", INFRA / "tools/iam_render.py")
iam_render = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(iam_render)


def _keys() -> dict[str, dict]:
    keys = {}
    for template in sorted((INFRA / "templates").glob("*.yaml")):
        parsed, errors = decode(str(template))
        assert not errors, template
        # The key tags as host.py plans them (iam_render fills {"Aigp::KeyTag": ...} from the matrix file).
        parsed = iam_render.fold_environment(  # and the environment names as np plans them
            iam_render.render_key_tags(json.loads(json.dumps(parsed)), stem=template.stem), "np")
        for name, body in parsed["Resources"].items():
            if body["Type"] == "AWS::KMS::Key":
                keys[f"{template.stem}.{name}"] = body
    return keys


def per_stage(rows: list[dict], stages: dict[str, str]) -> list[dict]:
    """A per_stage row once per stage: Sid + stage name, ${StageResourcePrefix} -> that stage's prefix parameter."""
    expanded = []
    for row in rows:
        if not row.get("per_stage"):
            expanded.append(row)
            continue
        assert stages and STAGE_PREFIX in json.dumps(row), row.get("sid")
        for stage, parameter in stages.items():
            text = json.dumps({k: v for k, v in row.items() if k != "per_stage"}).replace(STAGE_PREFIX, f"${{{parameter}}}")
            expanded.append({**json.loads(text), "sid": row["sid"] + stage.title()})
    return expanded


def render(rows: list[dict], stages: dict[str, str] | None = None) -> list[dict]:
    """Key policy statements for the matrix `rows`, per stage, without identity-policy or grant paths."""
    statements = []
    for row in per_stage(rows, stages or {}):
        if str(row.get("path_kind", "")).startswith(("iam-policy", "grant")):
            continue  # granted by an identity policy or a service's KMS grant, not by the key policy
        assert set(row) <= ROW_FIELDS, set(row) - ROW_FIELDS
        assert row["path_kind"] and row["operations"] and row["evidence"]
        statement = {
            "Sid": row.get("sid"),
            "Effect": row.get("effect", "Allow"),
            "Principal": row["principal"],
            "Action": row["operations"],
            "Resource": "*",
            "Condition": row.get("conditions"),
        }
        statements.append({k: v for k, v in statement.items() if v is not None})
    return statements


def _normalised(statements: list[dict]) -> list[dict]:
    return [
        {**s, "Action": [s["Action"]] if isinstance(s["Action"], str) else s["Action"]}
        for s in statements
    ]


def test_every_key_has_exactly_one_matrix_file():
    assert {path.stem for path in MATRIX.glob("*.yaml")} == set(_keys())


@pytest.mark.finding("F1.1")
@pytest.mark.parametrize("key", sorted(_keys()))
def test_key_policy_is_rendered_from_its_matrix(key):
    matrix = yaml.safe_load((MATRIX / f"{key}.yaml").read_text(encoding="utf-8"))
    template, name = key.split(".", 1)
    assert (matrix["template"], matrix["key"]) == (f"{template}.yaml", name)
    policy = _keys()[key]["Properties"]["KeyPolicy"]
    assert _normalised(policy["Statement"]) == render(matrix["rows"], matrix.get("stages"))


def test_an_unlisted_statement_fails_the_render():
    rows = [
        {
            "principal": {"Service": "logs.amazonaws.com"},
            "path_kind": "service",
            "operations": ["kms:Decrypt"],
            "evidence": "fixture",
        }
    ]
    extra = render(rows) + [
        {"Effect": "Allow", "Principal": "*", "Action": ["kms:*"], "Resource": "*"}
    ]
    assert _normalised(extra) != render(rows)


def test_one_use_case_key_per_use_case_created_once_and_never_by_a_stage():
    """Owner rule (prod option A): the use-case key stack is the only template that creates the use-case key, with
    rotation on; the stage template creates no key and takes it as UseCaseKeyArn; np creates it once per use case."""
    keys = _keys()
    tag = yaml.safe_load((MATRIX / "use-case-key.UseCaseKey.yaml").read_text(encoding="utf-8"))["tags"]["aigp:component"]
    use_case_keys = [name for name, body in keys.items()
                     if {"Key": "aigp:component", "Value": tag} in body["Properties"].get("Tags", [])]
    assert use_case_keys == ["use-case-key.UseCaseKey"]
    assert keys["use-case-key.UseCaseKey"]["Properties"]["EnableKeyRotation"] is True
    assert not [name for name in keys if name.startswith("use-case-dedicated-services.")]
    stage, _ = decode(str(INFRA / "templates/use-case-dedicated-services.yaml"))
    assert stage["Parameters"]["UseCaseKeyArn"]["Type"] == "String"
    refs = yaml.safe_load((MATRIX / "references/parameters.yaml").read_text(encoding="utf-8"))["parameters"]
    assert refs["UseCaseKeyArn"] == "use-case-key.UseCaseKey"
    config = runpy.run_path(str(INFRA / "tools/environments.py"))["load"]("np")
    steps = [step for step in config["stack_steps"].values() if step["template"].endswith("/use-case-key.yaml")]
    use_cases = [step["parameters"]["UseCaseRef"] for step in steps]
    assert use_cases and len(use_cases) == len(set(use_cases)), "one key step per use case"
    assert all(step["stack"] not in config["teardown"]["stateless"] for step in steps)  # np down never deletes it


def test_each_stage_gets_its_own_key_policy_statements_from_the_matrix():
    matrix = yaml.safe_load((MATRIX / "use-case-key.UseCaseKey.yaml").read_text(encoding="utf-8"))
    hub = json.loads((INFRA / "config/np-hub-v2.json").read_text(encoding="utf-8"))
    assert list(matrix["stages"]) == hub["ci_cd"]["cd_stages"]
    template, _ = decode(str(INFRA / "templates/use-case-key.yaml"))
    assert set(matrix["stages"].values()) <= set(template["Parameters"])
    statements = render(matrix["rows"], matrix["stages"])
    for stage, parameter in matrix["stages"].items():
        mine = [item for item in statements if item["Sid"].endswith(stage.title())]
        assert {item["Sid"] for item in mine} == {"S3VectorsIndexing" + stage.title(), "StageSeparation" + stage.title(),
                                             "CloudWatchLogsEncryptsStageLogGroups" + stage.title()}
        others = [f"${{{name}}}" for name in matrix["stages"].values() if name != parameter]
        text = json.dumps(mine)
        assert f"${{{parameter}}}" in text and not any(name in text for name in others)
    (deny,) = [item for item in statements if item["Sid"] == "StageSeparationDev"]
    assert deny["Effect"] == "Deny" and set(deny["Condition"]) == {"ArnLike", "StringNotLike", "Null"}


def _statements(resource: dict) -> list[dict]:
    """Statements of a role's inline policies, or of a managed policy."""
    properties = resource["Properties"]
    documents = [properties["PolicyDocument"]] if "PolicyDocument" in properties else [
        policy["PolicyDocument"] for policy in properties.get("Policies", [])]
    return [statement for document in documents for statement in document["Statement"]]


def test_release_signing_rows_are_every_statement_that_grants_the_key():
    """Every principal that signs or verifies with the release key has a row whose operations are its statements."""
    matrix = yaml.safe_load((MATRIX / "external/release-signing.yaml").read_text(encoding="utf-8"))
    parsed, errors = decode(str(ROOT / matrix["template"]))
    assert not errors
    resources = json.loads(json.dumps(parsed))["Resources"]
    assert resources["ReleaseSigningKeyAlias"]["Properties"]["AliasName"] == {
        "Fn::Sub": matrix["alias"].replace("-prod-", "-${EnvironmentName}-")}
    granting = {(name, statement["Sid"]) for name, body in resources.items()
                if body["Type"] in {"AWS::IAM::Role", "AWS::IAM::ManagedPolicy"} for statement in _statements(body)
                if statement["Resource"] == {"Fn::GetAtt": ["ReleaseSigningKey", "Arn"]}}
    rows = [row for row in matrix["rows"] if row["principal"].startswith("codeartifact.")]
    assert {(row["policy"], sid) for row in rows for sid in row["statements"]} == granting
    for row in rows:
        role = row["principal"].removeprefix("codeartifact.")
        if row["policy"] != role:  # a managed policy: the role must attach it
            assert {"Ref": row["policy"]} in resources[role]["Properties"]["ManagedPolicyArns"], role
        actions = [statement["Action"] for statement in _statements(resources[row["policy"]])
                   if statement["Sid"] in row["statements"]]
        assert sorted(actions) == sorted(row["operations"]), role
    readers = {name for name, body in resources.items() if body["Type"] == "AWS::IAM::Role"
               and {"Ref": "ReleaseReaderManagedPolicy"} in body["Properties"].get("ManagedPolicyArns", [])}
    assert readers == {row["principal"].removeprefix("codeartifact.") for row in rows
                       if row["policy"] == "ReleaseReaderManagedPolicy"}
    live, errors = decode(str(INFRA / "templates/np-live-check-role.yaml"))
    assert not errors
    (statement,) = [item for item in _statements(json.loads(json.dumps(live))["Resources"]["LiveCheckRole"])
                    if item.get("Sid") == "ReleaseSigningKeySignOnly"]
    (row,) = [row for row in matrix["rows"] if row["principal"] == "LiveCheckRole"]
    assert statement["Action"] == row["operations"] and statement["Resource"] == {"Ref": "ReleaseSigningKeyArn"}


def test_the_live_check_reads_a_cmk_memory_through_agentcore_from_its_use_case_key_row():
    """np 2026-12-10: GetMemory on the probe's CMK Memory needs the use-case key (incl. GenerateDataKey) via bedrock-agentcore."""
    matrix = yaml.safe_load((MATRIX / "use-case-key.UseCaseKey.yaml").read_text(encoding="utf-8"))
    (row,) = [row for row in matrix["rows"] if row.get("role_sid") == "NpUseCaseMemoryKeyReads"]
    live, errors = decode(str(INFRA / "templates/np-live-check-role.yaml"))
    assert not errors
    (statement,) = [item for item in _statements(json.loads(json.dumps(live))["Resources"]["LiveCheckRole"])
                    if item.get("Sid") == row["role_sid"]]
    assert row["principal"] == "LiveCheckRole" and row["operations"] == ["kms:Decrypt", "kms:DescribeKey", "kms:GenerateDataKey"]
    assert statement["Action"] == row["operations"] and statement["Condition"] == row["conditions"]
    assert statement["Resource"] == {"Fn::Sub": "arn:${AWS::Partition}:kms:${AWS::Region}:${AWS::AccountId}:key/*"}



def test_the_console_build_memory_view_reads_a_cmk_memory_through_agentcore_only():
    """np 2026-12-12: the Console's GetMemory (Build step 7) needs the use-case key via bedrock-agentcore, owner approved."""
    matrix = yaml.safe_load((MATRIX / "use-case-key.UseCaseKey.yaml").read_text(encoding="utf-8"))
    rows = {row.get("role_sid"): row for row in matrix["rows"] if row["principal"] in ("ConsoleApiRole", "LiveCheckRole")}
    console, live = rows["BuildPackageMemoryKey"], rows["NpUseCaseMemoryKeyReads"]
    assert console["principal"] == "ConsoleApiRole" and "owner approved 2026-12-12 16:33 +08" in console["evidence"]
    assert (console["operations"], console["conditions"]) == (live["operations"], live["conditions"])

def test_the_key_inventory_holds_only_metadata_reads():
    matrix = yaml.safe_load((MATRIX / "external/key-inventory.yaml").read_text(encoding="utf-8"))
    for row in matrix["rows"]:
        assert all(op.split(":", 1)[1].startswith(("Describe", "List")) and "*" not in op
                   for op in row["operations"]), row


# --- T3.2: every caller of a resource on a key is simulated against its rendered role and the key's matrix rows ---

SERVICE_OF = {"AWS::DynamoDB::Table": "dynamodb", "AWS::SQS::Queue": "sqs", "AWS::S3::Bucket": "s3"}


def _host():
    spec = importlib.util.spec_from_file_location("kms_matrix_host", INFRA / "tools/host.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _refs(value) -> set[str]:
    """Logical ids a value names through Ref, GetAtt or Sub."""
    if isinstance(value, list):
        return set().union(*map(_refs, value)) if value else set()
    if not isinstance(value, dict):
        return set()
    found = set()
    for key, item in value.items():
        if key == "Ref":
            found.add(item)
        elif key == "Fn::GetAtt":
            found.add(item[0] if isinstance(item, list) else item.split(".", 1)[0])
        elif key == "Fn::Sub":
            text = item if isinstance(item, str) else item[0]
            found |= {name.split(".", 1)[0] for name in re.findall(r"\$\{([^}!]+)\}", text)}
            found |= _refs(item[1:]) if isinstance(item, list) else set()
        else:
            found |= _refs(item)
    return found


def _role_statements(resources: dict, role: str) -> list[dict]:
    """The role's Allow statements as planned, every Fn::If branch on (an optional statement may be present)."""
    documents = [policy.get("Fn::If", [None, policy])[1]["PolicyDocument"]
                 for policy in resources[role]["Properties"].get("Policies", [])]
    documents += [body["Properties"]["PolicyDocument"] for body in resources.values()
                  if body.get("Type") in {"AWS::IAM::Policy", "AWS::IAM::ManagedPolicy"}
                  and {"Ref": role} in body["Properties"].get("Roles", [])]
    statements = [item.get("Fn::If", [None, item])[1] for document in documents for item in document["Statement"]]
    return [item for item in statements if item.get("Effect") == "Allow"]


def _actions(statement: dict) -> list[str]:
    return [statement["Action"]] if isinstance(statement["Action"], str) else statement["Action"]


def _allows(statement: dict, operation: str, key: str, via: str) -> bool:
    """IAM's decision for one Allow statement on ``key``: the action, the key's ARN and a kms:ViaService (or no)
    condition, the template's Region and URL suffix substituted."""
    if operation not in _actions(statement) or key not in _refs(statement["Resource"]):
        return False
    condition = statement.get("Condition") or {}
    if not condition:
        return True
    wanted = (condition.get("StringEquals") or {}).get("kms:ViaService")
    text = wanted.get("Fn::Sub") if isinstance(wanted, dict) else wanted
    return set(condition) == {"StringEquals"} and isinstance(text, str) and text.replace(
        "${AWS::Region}", "r").replace("${AWS::URLSuffix}", "amazonaws.com") == f"{via}.r.amazonaws.com"


def caller_denials(template: dict, stem: str, matrix: Path = MATRIX) -> list[str]:
    """Each role statement that calls a resource encrypted under a key of the template: the KMS operations that call
    makes as the caller (references/runtime-key-actions.yaml) simulated against the role's own statements (identity
    side) and the key's matrix rows (key side, the role's row through the root delegation)."""
    runtime = yaml.safe_load((matrix / "references/runtime-key-actions.yaml").read_text(encoding="utf-8"))["services"]
    resources = template["Resources"]
    keys = {name for name, body in resources.items() if body["Type"] == "AWS::KMS::Key"}
    encrypted = {name: (key, SERVICE_OF[body["Type"]]) for name, body in resources.items()
                 if body["Type"] in SERVICE_OF for key in _refs(body.get("Properties")) & keys}
    denials = []
    for role in sorted(name for name, body in resources.items() if body["Type"] == "AWS::IAM::Role"):
        statements = _role_statements(resources, role)
        needs: dict[tuple[str, str], set[str]] = {}
        for statement in statements:
            for target in _refs(statement["Resource"]) & set(encrypted):
                key, service = encrypted[target]
                for action in _actions(statement):
                    prefix, _, call = action.partition(":")
                    for entry in runtime.values():
                        if entry.get("service", prefix) == service == prefix and call in entry["calls"]:
                            needs.setdefault((key, service), set()).update(entry["key_actions"])
        for (key, via), operations in sorted(needs.items()):
            rows = yaml.safe_load((matrix / f"{stem}.{key}.yaml").read_text(encoding="utf-8"))["rows"]
            for operation in sorted(operations):
                if not any(_allows(item, operation, key, via) for item in statements):
                    denials.append(f"{role}: {operation} on {key} via {via} is not in its role policy")
                if not any(row.get("principal") == role and operation in row["operations"] for row in rows):
                    denials.append(f"{role}: {operation} on {key} has no {stem}.{key} matrix row")
    return denials


def test_every_caller_of_a_resource_on_a_console_key_is_allowed_by_its_role_and_its_matrix_row():
    """Finding 17: the registry readers had no row, only its creator. Each caller is simulated, not compared."""
    assert caller_denials(_host().load_planned_template(), "console") == []


def test_a_caller_without_the_key_operation_or_without_a_row_is_denied(tmp_path):
    (tmp_path / "references").mkdir()
    (tmp_path / "references/runtime-key-actions.yaml").write_text(yaml.safe_dump({"services": {"dynamodb": {
        "calls": ["PutItem"], "key_actions": ["kms:Decrypt"]}}}))
    (tmp_path / "t.Key.yaml").write_text(yaml.safe_dump({"rows": [{"principal": "Writer", "operations": ["kms:Decrypt"]}]}))
    write = {"Effect": "Allow", "Action": "dynamodb:PutItem", "Resource": {"Fn::GetAtt": ["Table", "Arn"]}}
    key = {"Effect": "Allow", "Action": ["kms:Decrypt"], "Resource": {"Fn::GetAtt": ["Key", "Arn"]},
           "Condition": {"StringEquals": {"kms:ViaService": {"Fn::Sub": "dynamodb.${AWS::Region}.${AWS::URLSuffix}"}}}}

    def template(**roles):
        return {"Resources": {
            "Key": {"Type": "AWS::KMS::Key"},
            "Table": {"Type": "AWS::DynamoDB::Table", "Properties": {"SSESpecification": {
                "KMSMasterKeyId": {"Fn::GetAtt": ["Key", "Arn"]}}}},
            **{name: {"Type": "AWS::IAM::Role", "Properties": {"Policies": [{"PolicyName": "P", "PolicyDocument": {
                "Statement": statements}}]}} for name, statements in roles.items()}}}

    assert caller_denials(template(Writer=[write, key]), "t", tmp_path) == []
    s3 = {**key, "Condition": {"StringEquals": {"kms:ViaService": {"Fn::Sub": "s3.${AWS::Region}.${AWS::URLSuffix}"}}}}
    assert caller_denials(template(Writer=[write, s3], Other=[write, key]), "t", tmp_path) == [
        "Other: kms:Decrypt on Key has no t.Key matrix row",
        "Writer: kms:Decrypt on Key via dynamodb is not in its role policy"]


def _np_key_allows(principal: str, operation: str, context: dict[str, str]) -> bool:
    """The np key policy (rendered from its matrix) for one service request; only the operators the rows use."""
    subs = {"${AWS::Partition}": "aws", "${AWS::Region}": "us-west-2", "${AWS::AccountId}": "111122223333"}

    def value(v):
        text = v["Fn::Sub"] if isinstance(v, dict) else v
        for name, sub in subs.items():
            text = text.replace(name, sub)
        return text

    matrix = yaml.safe_load((MATRIX / "np-gateway-key.GatewayKey.yaml").read_text(encoding="utf-8"))
    for statement in _normalised(render(matrix["rows"])):
        if statement["Principal"].get("Service") != principal:
            continue
        if not any(re.fullmatch(a.replace("*", ".*"), operation) for a in statement["Action"]):
            continue
        conditions = statement.get("Condition", {})
        assert set(conditions) <= {"StringEquals", "StringLike", "ArnLike"}, conditions
        if all(
            key in context and (
                context[key] == value(want) if op == "StringEquals"
                else re.fullmatch(value(want).replace("*", ".*"), context[key]) is not None
            )
            for op, pairs in conditions.items() for key, want in pairs.items()
        ):
            return True
    return False


def test_cloudtrail_encrypts_only_the_np_data_events_trail_under_the_np_key():
    step = runpy.run_path(str(INFRA / "tools/environments.py"))["load"]("np")["stack_steps"]["np-agentcore-data-events"]
    assert step["from_outputs"]["PlatformEncryptionKeyArn"] == "aigp-np-gw-key/GatewayKeyArn"
    # The template names the trail after its stack, so the key policy's trail ARN must be that stack.
    trail = f"arn:aws:cloudtrail:us-west-2:111122223333:trail/{step['stack']}"
    other = "arn:aws:cloudtrail:us-west-2:111122223333:trail/aigp-np-other"
    own = {"aws:SourceArn": trail, "kms:EncryptionContext:aws:cloudtrail:arn": trail}

    assert _np_key_allows("cloudtrail.amazonaws.com", "kms:GenerateDataKey", own)
    assert _np_key_allows("cloudtrail.amazonaws.com", "kms:DescribeKey", {"aws:SourceArn": trail})
    assert not _np_key_allows("cloudtrail.amazonaws.com", "kms:GenerateDataKey", {"aws:SourceArn": trail})
    assert not _np_key_allows("cloudtrail.amazonaws.com", "kms:GenerateDataKey", {**own, "aws:SourceArn": other})
    assert not _np_key_allows("cloudtrail.amazonaws.com", "kms:GenerateDataKey",
                              {**own, "kms:EncryptionContext:aws:cloudtrail:arn": other})
    assert not _np_key_allows("cloudtrail.amazonaws.com", "kms:DescribeKey", {"aws:SourceArn": other})
    assert not _np_key_allows("cloudtrail.amazonaws.com", "kms:Decrypt", own)


# --- T9.9: one key set per environment; Bucket Keys on the audit archive ---

KEY_SET = MATRIX / "references/key-set.yaml"
KEY_TEMPLATES = sorted([*(INFRA / "templates").glob("*.yaml"), *(ROOT / "infra/cloudformation").rglob("*.yaml")])


def _in_set(key_set: dict) -> set[str]:
    return {key for env in key_set["environments"].values() for value in env.values()
            for key in ([value] if isinstance(value, str) else value)}


def keys_outside_set(templates: list[Path], key_set: dict) -> list[str]:
    """Each template key must be in the key set, or retiring with DeletionPolicy Retain."""
    allowed, failures = _in_set(key_set), []
    for template in templates:
        parsed, errors = decode(str(template))
        assert not errors, template
        for name, body in parsed["Resources"].items():
            key = f"{template.stem}.{name}"
            if body["Type"] != "AWS::KMS::Key" or key in allowed:
                continue
            if key not in key_set["retiring"]:
                failures.append(f"{key} is outside the key set")
            elif body.get("DeletionPolicy") != "Retain":
                failures.append(f"{key} is retiring without DeletionPolicy Retain")
    return failures


def test_every_template_key_is_in_the_environment_key_set():
    key_set = yaml.safe_load(KEY_SET.read_text(encoding="utf-8"))
    assert keys_outside_set(KEY_TEMPLATES, key_set) == []
    environments = key_set["environments"]
    assert set(environments) == {"np", "prod"} and all(len(env["signing"]) == 5 for env in environments.values())
    found = {f"{t.stem}.{name}" for t in KEY_TEMPLATES for name, body in decode(str(t))[0]["Resources"].items()
             if body["Type"] == "AWS::KMS::Key"}
    assert _in_set(key_set) | set(key_set["retiring"]) == found, "the key set names a key no template creates"


def test_a_template_key_outside_the_set_fails_the_gate(tmp_path):
    template = tmp_path / "extra.yaml"
    template.write_text("Resources:\n  NewKey:\n    Type: AWS::KMS::Key\n    Properties: {}\n"
                        "  OldKey:\n    Type: AWS::KMS::Key\n    Properties: {}\n")
    key_set = {"environments": {"np": {"platform_data": "console.ConsoleKey"}}, "retiring": {"extra.OldKey": {}}}
    assert keys_outside_set([template], key_set) == [
        "extra.NewKey is outside the key set", "extra.OldKey is retiring without DeletionPolicy Retain"]


def test_the_audit_archive_uses_a_bucket_key_and_no_audit_key_condition_names_an_object():
    parsed, errors = decode(str(ROOT / "infra/cloudformation/delivery/codeartifact.yaml"))
    assert not errors
    resources = json.loads(json.dumps(parsed))["Resources"]
    (rule,) = resources["PackageAuditArchive"]["Properties"]["BucketEncryption"]["ServerSideEncryptionConfiguration"]
    assert rule["BucketKeyEnabled"] is True
    # With a Bucket Key S3 sends the bucket ARN as aws:s3:arn, so a condition on an object ARN would deny.
    assert "aws:s3:arn" not in json.dumps(resources["AuditEncryptionKey"])


def test_the_hookup_table_and_np_log_groups_moved_to_the_platform_key():
    """Only resources whose key changes in place (DynamoDB SSE, log group KmsKeyId) moved off the np Gateway key."""
    config = runpy.run_path(str(INFRA / "tools/environments.py"))["load"]("np")
    for step in ("np-hookup", "np-provisioning", "np-bedrock-invocation-logging"):
        assert config["stack_steps"][step]["from_outputs"]["PlatformEncryptionKeyArn"] == "aigp-np-console/ConsoleKeyArn"
    refs = yaml.safe_load((MATRIX / "references/parameters.yaml").read_text(encoding="utf-8"))["parameters"]
    assert refs["HookupTableKeyArn"] == "console.ConsoleKey"
