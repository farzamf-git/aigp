"""Role policies rendered from the IAM catalog when host.py plans a template (T3.1): the one writer of their statements.

Owners: the actions are the IAM catalog's (``iam-catalog/aigp-iam.yaml`` requirements and the AIGP requirements
they extend); the Sid, Resource, Condition and CloudFormation condition (``If``) of each statement are the role's
grants file (``iam-catalog/grants/<template>.<LogicalId>.yaml``). The template keeps the policy containers (the
role's inline ``PolicyName`` entries and its policy resources, with their conditions) without a ``PolicyDocument``;
``render`` fills them. No rendered copy is committed: host.py plans the rendered template, check_cfn.py lints it.

A KMS grant may name its kms-access-matrix row (``KeyRow``, T3.2): the row whose principal is the role and whose
``role_sid`` is the grant's Sid supplies the Action and, when it has conditions, the Condition, so one row owns a key use
on both sides (the key policy renders its other rows). A grant names one requirement the role holds; ``Action`` selects from it, and without ``Action`` the grant takes all
of the requirement's actions, so a catalog change reaches the change set with no template edit. Refused: keys other
than the grant keys (NotAction, NotResource, Effect, Principal), wildcard actions, actions outside the requirement, a
requirement the role does not hold or no grant uses, Ref/GetAtt/Sub names and conditions the template does not
declare, a container the template does not have, one that already holds a document, and one left without grants.
Statements land in the container the grants file names. A ManagedPolicy container is packed (T3.4): its statements
fill it in grants order up to IAM's size limit, the rest spill into copies named ``<container>Part2``, ``Part3`` and so
on (same condition, roles and description), so a statement change moves only the parts from its own onward and no
part is renamed. Sizes err high (every optional statement present, every parameter a full ARN); the deploy preflight
re-checks with the real parameters, and inline containers are left to it. Refused: one statement over the limit
alone, a part name the template already uses, and a role over IAM's managed-policies-per-role limit. The limits are
resource-requirements' (``deploy_preflight.iam_limit``); the size is ``deploy_preflight``'s, counted the way IAM does.

Platform OAuth scopes come from the token catalog (``token-catalog/aigp-tokens.yaml`` platform_scopes, T4.2): a template
names a scope as ``{"Aigp::Scope": <name>}`` (or ``Aigp::ScopeServer``, ``Aigp::ScopeEntry``) and ``render`` fills the
value. A bare name is the first listed server's; ``<server>/<name>`` names another server's. Refused: a server or name
the catalog does not list and any other ``Aigp::`` key.

A key's tags come from its kms-access-matrix file (``<template>.<key>.yaml`` ``tags``): ``{"Aigp::KeyTag": <tag key>}``
is that tag's value. Refused: a tag key no matrix file of the template lists.

An AppConfig validator's schema comes from its reader's pydantic model (T9.2): ``{"Aigp::AppConfigSchema":
"<module>:<Model>"}`` is ``control_bundles.appconfig_schema`` of that model, so the reader owns the document shape and
no copy of it is committed. Refused: a value that is not ``<module>:<Model>`` or names no pydantic model.

A composed template (the use-case binding, T8.12) names its resources by ``{"Aigp::Include": {Template, Parameters,
Resources}}``: each include is the named template rendered as above (its own grants, matrix tags and scopes), its
logical IDs, conditions and rules prefixed with the include's name, its parameters replaced by the include's values
(or their defaults). ``Properties`` adds properties the included template leaves unset (in the composed template's
names, such as the binding's role names); ``Resources`` keeps a subset; a DependsOn on a resource left out is dropped (it exists outside,
such as the pool's resource server). The included template stays the one owner of its resources; the composed
template declares its own Parameters and Outputs. Refused: a referenced parameter with no value or default, a Sub
of a value that is not a Ref, GetAtt or string, a property the included template already sets, and a name the
composed template already uses.

A template whose names derive from the environment declares ``AigpEnvironmentName`` and writes
``!Sub "aigp-${AigpEnvironmentName}-..."`` (owner decision 16 Dec); ``render(environment=...)`` fills it in place
(``fold_environment``), so the planned template holds the names and np's is byte-identical to its literal form.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import re
import sys
from collections.abc import Callable
from functools import cache
from pathlib import Path
from typing import Any

import yaml

from agentic_harness_delivery.iam.manifest.loader import load_iam_manifest

ROOT = Path(__file__).resolve().parents[4]
CATALOG = ROOT / "apps/console/infra/iam-catalog/aigp-iam.yaml"
REQUIREMENTS = ROOT / "blueprints/delivery/iam/manifests/harness-permissions.yaml"
GRANTS = CATALOG.parent / "grants"
GRANT_KEYS = frozenset({"Sid", "Requirement", "Action", "Resource", "Condition", "If", "KeyRow"})
MATRIX = ROOT / "apps/console/infra/kms-access-matrix"
TEMPLATES = ROOT / "apps/console/infra/templates"  # where an Aigp::Include names its template
TOKENS = ROOT / "apps/console/infra/token-catalog/aigp-tokens.yaml"
# What render reads besides the template, by its keyword (live_runner renders a past revision with that revision's).
SOURCES = {"grants": GRANTS, "requirements": REQUIREMENTS, "catalog": CATALOG, "tokens": TOKENS, "matrix": MATRIX}
KEY_TAG = "Aigp::KeyTag"
SCHEMA = "Aigp::AppConfigSchema"
SCOPE_MARKERS = frozenset({"Aigp::Scope", "Aigp::ScopeServer", "Aigp::ScopeEntry"})
POLICY_TYPES = frozenset({"AWS::IAM::Policy", "AWS::IAM::ManagedPolicy"})
SUB_NAME = re.compile(r"\$\{([^}!][^}]*)\}")
NO_VALUE = {"Ref": "AWS::NoValue"}
MANAGED = "AWS::IAM::ManagedPolicy"
# Pseudo parameters for plan-time sizes, chosen long so the packer errs high (CloudFormation stack names reach 128);
# the account is built, not written, so no account literal sits in a tool (the live-state scan).
PLAN_PSEUDO = {"account": "0" * 12, "region": "ap-southeast-4", "stack": "x" * 128}


ENVIRONMENT = "AigpEnvironmentName"  # the plan-time parameter fold_environment fills (AigpEnvironment is a deploy-time one)


class RenderError(ValueError):
    """A grants file the renderer refuses; the message names the file, the statement and the cause."""


@cache
def _preflight():
    """tools/deploy_preflight.py: the one owner of the IAM size rule and the limits it reads."""
    if "aigp_console_deploy_preflight" not in sys.modules:
        spec = importlib.util.spec_from_file_location("aigp_console_deploy_preflight",
                                                      Path(__file__).with_name("deploy_preflight.py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    return sys.modules["aigp_console_deploy_preflight"]


@cache
def _manifest(requirements: Path, catalog: Path):
    return load_iam_manifest(requirements, catalog)


@cache
def _matrix(path: Path) -> list[dict[str, Any]]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["rows"]


@cache
def _platform_scopes(tokens: Path) -> dict[str, dict[str, str]]:
    owners = yaml.safe_load(tokens.read_text(encoding="utf-8"))["platform_scopes"]
    return {owner["resource_server"]: {item["name"]: item["description"] for item in owner["scopes"]} for owner in owners}


def render_scopes(value: Any, *, source: str = "template", tokens: Path = TOKENS) -> Any:
    """``value`` with every scope marker replaced by the token catalog's platform scope (a new value)."""
    servers = _platform_scopes(tokens)

    def fill(item: Any) -> Any:
        if isinstance(item, list):
            return [fill(part) for part in item]
        if not isinstance(item, dict):
            return item
        markers = [key for key in item if isinstance(key, str) and key.startswith("Aigp::")]
        if not markers:
            return {key: fill(part) for key, part in item.items()}
        marker = markers[0]
        ref = item[marker] if len(item) == 1 else None
        server, _, name = ref.rpartition("/") if isinstance(ref, str) else ("", "", None)
        server = server or next(iter(servers))
        if marker not in SCOPE_MARKERS or name not in servers.get(server, {}):
            raise RenderError(f"{source}: {marker} {ref!r} is not a platform scope in {tokens.name} platform_scopes")
        return {"Aigp::Scope": f"{server}/{name}", "Aigp::ScopeServer": server,
                "Aigp::ScopeEntry": {"ScopeName": name, "ScopeDescription": servers[server][name]}}[marker]
    return fill(value)


def render_schemas(value: Any, *, source: str = "template") -> Any:
    """``value`` with every ``{"Aigp::AppConfigSchema": "<module>:<Model>"}`` replaced by the model's draft-04 schema."""
    def fill(item: Any) -> Any:
        if isinstance(item, list):
            return [fill(part) for part in item]
        if not isinstance(item, dict):
            return item
        if set(item) != {SCHEMA}:
            return {key: fill(part) for key, part in item.items()}
        from pydantic import BaseModel

        from aigp_console_api.control_bundles import (
            appconfig_schema,  # only a template with the marker needs it
        )
        module, _, name = item[SCHEMA].partition(":") if isinstance(item[SCHEMA], str) else ("", "", "")
        model = getattr(importlib.import_module(module), name, None) if module and name else None
        if not (isinstance(model, type) and issubclass(model, BaseModel)):
            raise RenderError(f"{source}: {SCHEMA} {item[SCHEMA]!r} names no pydantic model as <module>:<Model>")
        return appconfig_schema(model)
    return fill(value)


def render_key_tags(value: Any, *, stem: str, matrix: Path = MATRIX) -> Any:
    """``value`` with every ``{"Aigp::KeyTag": <tag key>}`` replaced by the tag's value in the matrix files of template
    ``stem`` (a new value). Any other shape is left to ``render_scopes``, which refuses it."""
    def fill(item: Any) -> Any:
        if isinstance(item, list):
            return [fill(part) for part in item]
        if not isinstance(item, dict):
            return item
        if set(item) != {KEY_TAG}:
            return {key: fill(part) for key, part in item.items()}
        tags = {key: tag for path in sorted(matrix.glob(f"{stem}.*.yaml"))
                for key, tag in (yaml.safe_load(path.read_text(encoding="utf-8")).get("tags") or {}).items()}
        if not isinstance(item[KEY_TAG], str) or item[KEY_TAG] not in tags:
            raise RenderError(f"{stem}: {KEY_TAG} {item[KEY_TAG]!r} is not a tag of the {stem}.*.yaml matrix files")
        return tags[item[KEY_TAG]]
    return fill(value)


def _from_row(grant: dict[str, Any], logical_id: str, parameters: set[str], matrix: Path, where: str) -> dict[str, Any]:
    """A KMS grant's Action and Condition from its kms-access-matrix row (T3.2): the row whose principal is the role
    and whose ``role_sid`` is the grant's Sid. A bare template parameter name in the row's conditions renders as its
    Ref (the matrix files name parameters that way). Refused: an Action next to KeyRow, a Condition next to a row
    that has conditions, and a missing or ambiguous row."""
    if "Action" in grant:
        raise RenderError(f"{where}: Action and KeyRow both set; the matrix row owns the key operations")
    path = matrix / f"{grant['KeyRow']}.yaml"
    if not path.is_file():
        raise RenderError(f"{where}: no kms-access-matrix file {grant['KeyRow']}")
    rows = [row for row in _matrix(path) if row.get("principal") == logical_id and row.get("role_sid") == grant.get("Sid")]
    if len(rows) != 1:
        raise RenderError(f"{where}: {len(rows)} rows in {grant['KeyRow']} for {logical_id} role_sid {grant.get('Sid')}")
    (row,) = rows
    operations = row["operations"]
    out = {**grant, "Action": operations[0] if len(operations) == 1 else list(operations)}
    if "conditions" in row:
        if "Condition" in grant:
            raise RenderError(f"{where}: Condition and a matrix row with conditions both set; the row owns them")

        def ref(value: Any) -> Any:
            if isinstance(value, str) and value in parameters:
                return {"Ref": value}
            if isinstance(value, dict):
                return {key: ref(item) for key, item in value.items()}
            return [ref(item) for item in value] if isinstance(value, list) else value
        out["Condition"] = ref(row["conditions"])
    return out


def _names(value: Any) -> tuple[set[str], set[str]]:
    """(template names, condition names) a value refers to through Ref, Fn::GetAtt, Fn::Sub and Fn::If."""
    names: set[str] = set()
    conditions: set[str] = set()
    if isinstance(value, list):
        for item in value:
            more, cond = _names(item)
            names |= more
            conditions |= cond
    elif isinstance(value, dict):
        for key, item in value.items():
            if key == "Ref":
                names.add(item)
            elif key == "Fn::GetAtt":
                names.add(item[0] if isinstance(item, list) else str(item).split(".", 1)[0])
            elif key == "Fn::Sub":
                text, local = (item[0], item[1]) if isinstance(item, list) else (item, {})
                names |= {name.split(".", 1)[0] for name in SUB_NAME.findall(text)} - set(local)
                more, cond = _names(local)
                names |= more
                conditions |= cond
            else:
                if key == "Fn::If":
                    conditions.add(item[0])
                    item = item[1:]
                more, cond = _names(item)
                names |= more
                conditions |= cond
    return names, conditions


def _containers(resources: dict[str, Any], logical_id: str) -> dict[str, dict[str, Any]]:
    """Each policy container of the role by grants name: inline policies by PolicyName, policy resources (Policy,
    ManagedPolicy, and RolePolicy by its RoleName) by logical id; the value is the mapping that takes the PolicyDocument."""
    found: dict[str, dict[str, Any]] = {}
    for item in resources[logical_id].get("Properties", {}).get("Policies", []):
        body = item["Fn::If"][1] if isinstance(item, dict) and "Fn::If" in item else item
        found[body["PolicyName"]] = body
    for name, body in resources.items():
        properties = body.get("Properties", {}) if isinstance(body, dict) else {}
        if body.get("Type") in POLICY_TYPES and {"Ref": logical_id} in properties.get("Roles", []):
            found[name] = properties
        elif body.get("Type") == "AWS::IAM::RolePolicy" and properties.get("RoleName") == {"Ref": logical_id}:
            found[name] = properties
    return found


def _statement(grant: dict[str, Any], actions_of: dict[str, tuple[str, ...]], declared: set[str],
               conditions: set[str], where: str, *, logical_id: str = "", parameters: set[str] = frozenset(),
               matrix: Path = MATRIX) -> dict[str, Any]:
    extra = sorted(set(grant) - GRANT_KEYS)
    if extra:
        raise RenderError(f"{where}: {extra} are not grant keys (NotAction, Effect and Principal are not rendered)")
    if "KeyRow" in grant:
        grant = _from_row(grant, logical_id, parameters, matrix, where)
    ref = grant.get("Requirement")
    if ref not in actions_of:
        raise RenderError(f"{where}: requirement {ref!r} is not one the role holds in the catalog")
    if "Resource" not in grant:
        raise RenderError(f"{where}: no Resource")
    action = grant.get("Action", actions_of[ref][0] if len(actions_of[ref]) == 1 else list(actions_of[ref]))
    actions = [action] if isinstance(action, str) else list(action)
    wildcard = [a for a in actions if "*" in a]
    if wildcard:
        raise RenderError(f"{where}: wildcard actions {wildcard}")
    outside = [a for a in actions if a not in actions_of[ref]]
    if outside:
        raise RenderError(f"{where}: {outside} are not actions of {ref}")
    names, used_conditions = _names([grant["Resource"], grant.get("Condition")])
    if "If" in grant:
        used_conditions.add(grant["If"])
    unknown = sorted(n for n in names - declared if not n.startswith("AWS::"))
    unknown += sorted(f"condition {c}" for c in used_conditions - conditions)
    if unknown:
        raise RenderError(f"{where}: unknown placeholders {unknown}")
    statement = {**({"Sid": grant["Sid"]} if "Sid" in grant else {}), "Effect": "Allow",
                 "Action": action, "Resource": grant["Resource"],
                 **({"Condition": grant["Condition"]} if "Condition" in grant else {})}
    return {"Fn::If": [grant["If"], statement, NO_VALUE]} if "If" in grant else statement


def render_role(template: dict[str, Any], grants: dict[str, Any], *, source: str = "grants",
                requirements: Path = REQUIREMENTS, catalog: Path = CATALOG, matrix: Path = MATRIX) -> None:
    """Fill the policy containers of one role in ``template`` (in place) from its grants document."""
    manifest = _manifest(requirements, catalog)
    role = next((r for r in manifest.roles if r.role_id == grants["role"]), None)
    if role is None:
        raise RenderError(f"{source}: {grants['role']} is not a catalog role")
    logical_id = role.definition_source.rpartition("#Resources.")[2]
    resources = template.get("Resources", {})
    if resources.get(logical_id, {}).get("Type") != "AWS::IAM::Role":
        raise RenderError(f"{source}: the template has no role {logical_id}")
    actions_of = {ref: manifest.requirement_by_ref[ref].actions for ref in role.requirement_refs}
    declared = set(template.get("Parameters", {})) | set(resources)
    conditions = set(template.get("Conditions", {}))
    containers = _containers(resources, logical_id)
    used: set[str] = set()
    for name, items in grants["policies"].items():
        if name not in containers:
            raise RenderError(f"{source}: {logical_id} has no policy container {name}")
        if "PolicyDocument" in containers[name]:
            raise RenderError(f"{source}: {name} already holds a hand-written PolicyDocument")
        statements = []
        for index, grant in enumerate(items):
            statements.append(_statement(grant, actions_of, declared, conditions,
                                         f"{source} {name}[{index}] {grant.get('Sid', '')}".rstrip(),
                                         logical_id=logical_id, parameters=set(template.get("Parameters", {})),
                                         matrix=matrix))
            used.add(grant["Requirement"])
        containers[name]["PolicyDocument"] = {"Version": "2012-10-17", "Statement": statements}
    empty = sorted(name for name, body in containers.items() if "PolicyDocument" not in body)
    if empty:
        raise RenderError(f"{source}: {logical_id} containers {empty} have no grants")
    unused = sorted(set(actions_of) - used)
    if unused:
        raise RenderError(f"{source}: no grant uses {unused}; remove them from the role or grant them")
    for name in grants["policies"]:
        if resources.get(name, {}).get("Type") == MANAGED:
            _pack(template, name, source)
    preflight = _preflight()
    count, most = preflight.managed_policy_counts(template)[logical_id], preflight.iam_limit("AWS::IAM::Role",
                                                                                           "managed_policies")
    if count > most:
        raise RenderError(f"{source}: {logical_id} would have {count} managed policies, over IAM's {most} per role")


def _pack(template: dict[str, Any], name: str, source: str) -> None:
    """Split managed container ``name`` into stable parts that each fit IAM's managed policy size (in place)."""
    preflight = _preflight()
    limit = preflight.iam_limit(MANAGED, "document_chars")
    env = preflight.environment({}, {}, **PLAN_PSEUDO)
    resources = template["Resources"]

    def size(statements: list[Any]) -> int:
        present = [item["Fn::If"][1] if "Fn::If" in item else item for item in statements]  # every If on
        return preflight._policy_size({"Version": "2012-10-17", "Statement": present}, env, template)

    parts: list[list[Any]] = [[]]
    for statement in resources[name]["Properties"]["PolicyDocument"]["Statement"]:
        if parts[-1] and size([*parts[-1], statement]) > limit:
            parts.append([])
        parts[-1].append(statement)
        if len(parts[-1]) == 1 and size(parts[-1]) > limit:
            sid = (statement.get("Fn::If", [None, statement])[1]).get("Sid", "")
            raise RenderError(f"{source}: {name} statement {sid} alone is {size(parts[-1])} characters, over IAM's "
                              f"{limit} per managed policy")
    resources[name]["Properties"]["PolicyDocument"]["Statement"] = parts[0]
    for number, statements in enumerate(parts[1:], start=2):
        part = f"{name}Part{number}"
        if part in resources:
            raise RenderError(f"{source}: {part} (a packed part of {name}) is already a template resource")
        resources[part] = copy.deepcopy(resources[name])
        resources[part]["Properties"]["PolicyDocument"]["Statement"] = statements


INCLUDE = "Aigp::Include"
INCLUDE_KEYS = frozenset({"Template", "Parameters", "Resources", "Properties"})


def _sub_name(value: Any, where: str) -> str:
    """The ``${...}`` text a parameter value takes inside a component's Fn::Sub."""
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and set(value) == {"Ref"}:
        return f"${{{value['Ref']}}}"
    if isinstance(value, dict) and set(value) == {"Fn::GetAtt"}:
        target = value["Fn::GetAtt"]
        return f"${{{target if isinstance(target, str) else '.'.join(target)}}}"
    raise RenderError(f"{where}: a parameter used in Fn::Sub must be a string, Ref or GetAtt, not {value!r}")


def _included(name: str, spec: dict[str, Any], *, load: Callable[[Path], Any], folder: Path,
              sources: dict[str, Any]) -> dict[str, Any]:
    """One include, rendered and rewritten into the composed template's names (see the module docstring)."""
    if not isinstance(spec, dict) or not set(spec) <= INCLUDE_KEYS or "Template" not in spec:
        raise RenderError(f"{name}: {INCLUDE} takes {sorted(INCLUDE_KEYS)} with a Template")
    path = folder / spec["Template"]
    body = render(load(path), path.stem, load=load, **sources)
    resources = body.get("Resources") or {}
    keep = spec.get("Resources") or list(resources)
    if (set(keep) | set(spec.get("Properties") or {})) - set(resources):
        raise RenderError(f"{name}: {path.name} has no {sorted((set(keep) | set(spec.get('Properties') or {})) - set(resources))}")
    given = {**{key: item["Default"] for key, item in (body.get("Parameters") or {}).items() if "Default" in item},
             **(spec.get("Parameters") or {})}
    unknown = set(spec.get("Parameters") or {}) - set(body.get("Parameters") or {})
    if unknown:
        raise RenderError(f"{name}: {path.name} declares no parameter {sorted(unknown)}")
    conditions = set(body.get("Conditions") or {})
    local = set(keep)

    def param(key: str) -> Any:
        if key not in given:
            raise RenderError(f"{name}: {path.name} parameter {key} has no value and no default")
        return copy.deepcopy(given[key])

    def sub(text: str, own: set[str]) -> str:
        def one(match: re.Match) -> str:
            ref = match[1]
            head = ref.split(".", 1)[0]
            if ref in own or ref.startswith("AWS::"):
                return match[0]
            if head in local:
                return f"${{{name}{ref}}}"
            if ref in (body.get("Parameters") or {}):
                return _sub_name(param(ref), f"{name}.{ref}")
            raise RenderError(f"{name}: Fn::Sub names {ref}, which {path.name} does not declare or keep")
        return SUB_NAME.sub(one, text)

    def walk(item: Any) -> Any:
        if isinstance(item, list):
            return [walk(part) for part in item]
        if not isinstance(item, dict):
            return item
        if set(item) == {"Ref"}:
            ref = item["Ref"]
            return {"Ref": f"{name}{ref}"} if ref in local else param(ref) if ref in (body.get("Parameters") or {}) \
                else dict(item)
        if set(item) == {"Fn::GetAtt"}:
            target = item["Fn::GetAtt"]
            parts = target.split(".", 1) if isinstance(target, str) else list(target)
            return {"Fn::GetAtt": [f"{name}{parts[0]}" if parts[0] in local else parts[0], *parts[1:]]}
        if set(item) == {"Fn::Sub"}:
            value = item["Fn::Sub"]
            if isinstance(value, str):
                return {"Fn::Sub": sub(value, set())}
            return {"Fn::Sub": [sub(value[0], set(value[1])), walk(value[1])]}
        if set(item) == {"Condition"} and item["Condition"] in conditions:
            return {"Condition": f"{name}{item['Condition']}"}
        if set(item) == {"Fn::If"} and item["Fn::If"][0] in conditions:
            return {"Fn::If": [f"{name}{item['Fn::If'][0]}", *walk(item["Fn::If"][1:])]}
        return {key: walk(part) for key, part in item.items()}

    out: dict[str, Any] = {"Resources": {}, "Conditions": {}, "Rules": {}}
    for logical in keep:
        resource = walk(resources[logical])
        if resource.get("Condition") in conditions:
            resource["Condition"] = f"{name}{resource['Condition']}"
        depends = resource.get("DependsOn")
        if depends is not None:
            kept = [f"{name}{item}" for item in ([depends] if isinstance(depends, str) else depends) if item in local]
            resource.pop("DependsOn")
            if kept:
                resource["DependsOn"] = kept
        added = (spec.get("Properties") or {}).get(logical) or {}
        if set(added) & set(resource.get("Properties") or {}):
            raise RenderError(f"{name}: {path.name} {logical} already sets {sorted(set(added) & set(resource['Properties']))}")
        resource.setdefault("Properties", {}).update(copy.deepcopy(added))
        out["Resources"][f"{name}{logical}"] = resource
    out["Conditions"] = {f"{name}{key}": walk(value) for key, value in (body.get("Conditions") or {}).items()}
    out["Rules"] = {f"{name}{key}": walk(value) for key, value in (body.get("Rules") or {}).items()}
    return out


def compose(template: dict[str, Any], *, load: Callable[[Path], Any], folder: Path, **sources: Any) -> dict[str, Any]:
    """Expand every ``Aigp::Include`` resource of ``template`` in place (see the module docstring)."""
    resources = template.get("Resources") or {}
    for name in [key for key, value in resources.items() if isinstance(value, dict) and set(value) == {INCLUDE}]:
        spec = resources.pop(name)[INCLUDE]
        for section, items in _included(name, spec, load=load, folder=folder, sources=sources).items():
            target = template.setdefault(section, {})
            clash = set(items) & (set(target) | set(resources))
            if clash:
                raise RenderError(f"{name}: {sorted(clash)} already in the composed template")
            target.update(items)
    for section in ("Conditions", "Rules"):
        if section in template and not template[section]:
            template.pop(section)
    return template


def fold_environment(template: dict[str, Any], name: str | None) -> dict[str, Any]:
    """The template with its ``AigpEnvironmentName`` parameter filled by ``name`` at plan time (owner decision 16 Dec): every
    ``Ref AigpEnvironmentName`` becomes ``name``, every ``${AigpEnvironmentName}`` in a Sub becomes ``name`` (a Sub left with no
    variable becomes its string) and the parameter goes. An environment deploys exactly what the template would read
    with the name typed in, so a name that was a literal before renders byte-identical. ``name`` None, or a template
    without the parameter: unchanged. Refused: a name outside the parameter's AllowedPattern, or a use left over."""
    declared = (template.get("Parameters") or {}).get(ENVIRONMENT)
    if declared is None or name is None:
        return template
    if not re.fullmatch(declared.get("AllowedPattern", "").strip("^$") or ".+", name):
        raise RenderError(f"environment {name!r} does not match the template's {ENVIRONMENT} AllowedPattern")

    def walk(value: Any) -> Any:
        if isinstance(value, list):
            return [walk(item) for item in value]
        if not isinstance(value, dict):
            return value
        if value == {"Ref": ENVIRONMENT}:
            return name
        if set(value) == {"Fn::Sub"} and isinstance(value["Fn::Sub"], str):
            body = value["Fn::Sub"].replace("${" + ENVIRONMENT + "}", name)
            return body if "${" not in body else {"Fn::Sub": body}
        return {key: walk(item) for key, item in value.items()}

    parameters = {key: item for key, item in template["Parameters"].items() if key != ENVIRONMENT}
    folded = walk({key: item for key, item in template.items() if key != "Parameters"})
    if parameters:
        folded["Parameters"] = parameters
    if re.search(rf'\$\{{{ENVIRONMENT}\}}|"Ref": "{ENVIRONMENT}"', json.dumps(folded)):
        raise RenderError(f"a use of the {ENVIRONMENT} parameter is left after folding it")
    return folded


def render(template: dict[str, Any], stem: str, *, load: Callable[[Path], Any], grants: Path = GRANTS,
           requirements: Path = REQUIREMENTS, catalog: Path = CATALOG, tokens: Path = TOKENS,
           matrix: Path = MATRIX, environment: str | None = None) -> dict[str, Any]:
    """Fill the template's key tags from the KMS access matrix and its platform scopes from the token catalog, then render every role of template ``stem`` that
    has a grants file (in place); ``load`` reads a grants file with the caller's CloudFormation YAML loader, so the
    statements match the template's intrinsic form."""
    compose(template, load=load, folder=TEMPLATES, grants=grants, requirements=requirements, catalog=catalog,
            tokens=tokens, matrix=matrix)
    template.update(render_scopes(render_schemas(render_key_tags(template, stem=stem, matrix=matrix), source=stem),
                                  source=stem, tokens=tokens))
    for path in sorted(grants.glob(f"{stem}.*.yaml")):
        render_role(template, load(path), source=path.name, requirements=requirements, catalog=catalog, matrix=matrix)
    return fold_environment(template, environment)


def rendered(path: Path, *, load: Callable[[Path], Any], **kwargs: Any) -> dict[str, Any]:
    """A template file as host.py plans it: loaded with ``load``, its rendered roles filled."""
    return render(load(path), path.stem, load=load, **kwargs)
