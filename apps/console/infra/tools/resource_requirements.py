"""Resource requirements: the non-IAM facts about each CloudFormation resource type AIGP deploys.

One file per resource type in ``apps/console/infra/resource-requirements/`` (``AWS.<Service>.<Type>.yaml``):

- ``transform``, ``expands_to``: a SAM transform type and the registry types it expands to.
- ``key_property``: the property naming the customer managed key the type uses.
- ``async_states``: states in which a delete is refused, and how long to wait.
- ``fixed_names``: name properties that must be free before a create.
- ``compatibility``: what the resource needs of a resource it references (a GatewayTarget with ``Http`` needs a
  Gateway without ``ProtocolType: MCP``, and its Runtime restricted to Gateway traffic); ``compatibility_errors``
  checks resolved properties, offline (the np rehearsal and its gate test) and in a preflight that reads them.
- ``replacement_coupling``: inputs whose change replaces this resource must also change the resource it references (an
  ``AWS::Lambda::Version`` replaced while its function is unchanged fails); ``replacement_coupling_errors`` checks a
  template, offline (tests/unit/test_lambda_version_coupling.py).
- ``limits``: the service's size and count limits on the type (IAM's policy sizes, policies per role); ``limit``
  reads one, and a missing one raises ``KeyError`` (fail closed).

No IAM action lives here (owner decision 2026-11-11; tests/unit/test_deploy_coverage.py fails on one): deploy-time
permissions are the IAM module's (blueprints/delivery/iam/manifests/deploy-time/), run-time ones its
``run_time_permissions`` (harness-permissions.yaml), key actions the KMS module's
(kms-access-matrix/references/resource-type-key-actions.yaml, with the condition keys its key calls carry);
``tools/permissions.py`` reads them.
Stdlib, PyYAML and pydantic only.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

ROOT = Path(__file__).resolve().parents[4]
FOLDER = ROOT / "apps/console/infra/resource-requirements"
Handler = Literal["create", "read", "update", "delete", "list"]


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class AsyncState(Record):
    states: tuple[str, ...]
    refuses: tuple[Handler, ...]
    wait_seconds: int = Field(gt=0)
    evidence: str


class Compatibility(Record):
    """When ``when`` (a dotted property path) is set on this resource, the resource its ``reference`` property names
    (of ``referenced_type``) must not have any ``forbids`` path at the given value and must set every ``requires``.
    ``own_forbids``: paths this resource itself must not have at the given value, once the referenced resource sets
    ``when_referenced`` (a JWT_PASSTHROUGH target on a Gateway-only Runtime)."""

    when: str
    reference: str
    referenced_type: str
    forbids: dict[str, str] = {}
    requires: tuple[str, ...] = ()
    when_referenced: str | None = None
    own_forbids: dict[str, str] = {}
    evidence: str


class ReplacementCoupling(Record):
    """Every input (``Ref`` or ``Fn::Sub`` variable) of this resource's ``properties`` (each one's update requires
    replacement) must also feed the resource its ``reference`` property names, outside ``except_properties``."""

    reference: str
    properties: tuple[str, ...]
    except_properties: tuple[str, ...] = ()
    evidence: str


class Limit(Record):
    value: int = Field(gt=0)
    evidence: str


class Requirements(Record):
    type: str
    transform: str | None = None
    expands_to: tuple[str, ...] = ()
    key_property: str | None = None
    async_states: tuple[AsyncState, ...] = ()
    fixed_names: tuple[str, ...] = ()
    compatibility: tuple[Compatibility, ...] = ()
    replacement_coupling: tuple[ReplacementCoupling, ...] = ()
    limits: dict[str, Limit] = {}


def file_name(resource_type: str) -> str:
    return resource_type.replace("::", ".") + ".yaml"


@cache
def get(resource_type: str, folder: Path = FOLDER) -> Requirements:
    """The requirements of one type; a type without a file raises ``FileNotFoundError`` (fail closed)."""
    path = folder / file_name(resource_type)
    item = Requirements.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    if item.type != resource_type:
        raise ValueError(f"{path.name} describes {item.type}, not {resource_type}")
    return item


def limit(resource_type: str, name: str, folder: Path = FOLDER) -> int:
    return get(resource_type, folder).limits[name].value


def expanded(resource_type: str, folder: Path = FOLDER) -> tuple[str, ...]:
    """A transform type (``AWS::Serverless::*``) as the registry types it expands to; any other type as itself."""
    item = get(resource_type, folder)
    return tuple(t for kind in item.expands_to for t in expanded(kind, folder)) if item.transform else (resource_type,)


def async_states(resource_type: str, folder: Path = FOLDER) -> tuple[AsyncState, ...]:
    return tuple(state for kind in expanded(resource_type, folder) for state in get(kind, folder).async_states)


def _at(properties: dict, path: str):
    for part in path.split("."):
        if isinstance(properties, list) and part.isdigit() and int(part) < len(properties):
            properties = properties[int(part)]
        elif not isinstance(properties, dict) or part not in properties:
            return None
        else:
            properties = properties[part]
    return properties


def compatibility_errors(resource_type: str, properties: dict, referenced: dict[str, dict],
                         folder: Path = FOLDER) -> list[str]:
    """Each compatibility rule of ``resource_type`` its resolved ``properties`` break, with the rule's evidence.

    ``referenced`` maps a referenced type to the resolved properties of the resource the rule's ``reference`` names;
    a rule whose referenced resource is missing fails (fail closed)."""
    errors = []
    for rule in get(resource_type, folder).compatibility:
        if _at(properties, rule.when) is None:
            continue
        other = referenced.get(rule.referenced_type)
        if other is None:
            errors.append(f"{resource_type} with {rule.when}: its {rule.referenced_type} is unknown")
            continue
        errors += [f"{resource_type} with {rule.when} needs a {rule.referenced_type} without {path} {value} "
                   f"({rule.evidence})" for path, value in rule.forbids.items() if _at(other, path) == value]
        errors += [f"{resource_type} with {rule.when} needs a {rule.referenced_type} with {path} ({rule.evidence})"
                   for path in rule.requires if _at(other, path) is None]
        if rule.when_referenced is None or _at(other, rule.when_referenced) is not None:
            errors += [f"{resource_type} with {rule.when} must not set {path} {value} on a {rule.referenced_type}"
                       f"{f' with {rule.when_referenced}' if rule.when_referenced else ''} ({rule.evidence})"
                       for path, value in rule.own_forbids.items() if _at(properties, path) == value]
    return errors


def template_types(template: dict) -> set[str]:
    return {body["Type"] for body in (template.get("Resources") or {}).values() if isinstance(body, dict)}


def _inputs(value) -> set[str]:
    """The parameters and resources a template value reads: ``Ref``, ``Fn::GetAtt`` and ``Fn::Sub`` variables."""
    import re

    if isinstance(value, list):
        return {name for item in value for name in _inputs(item)}
    if not isinstance(value, dict):
        return set()
    found = set()
    for key, item in value.items():
        if key == "Ref" and isinstance(item, str):
            found.add(item)
        elif key == "Fn::GetAtt":
            found.add(item.split(".", 1)[0] if isinstance(item, str) else item[0])
        elif key == "Fn::Sub":
            text, names = (item, {}) if isinstance(item, str) else (item[0], item[1])
            found |= {name.split(".", 1)[0] for name in re.findall(r"\$\{(?!!)([^}]+)\}", text)
                      if name not in names and not name.startswith("AWS::")}
            found |= _inputs(names)
        else:
            found |= _inputs(item)
    return found


def replacement_coupling_errors(template: dict, folder: Path = FOLDER) -> list[str]:
    """Each resource of ``template`` whose replacement inputs do not all feed the resource it references (fail closed:
    a reference that is not a ``Ref`` to a resource of the template is an error)."""
    resources = template.get("Resources") or {}
    errors = []
    for name, body in resources.items():
        if not isinstance(body, dict):
            continue
        properties = body.get("Properties") or {}
        for rule in get(body["Type"], folder).replacement_coupling:
            target = properties.get(rule.reference)
            target = target.get("Ref") if isinstance(target, dict) else None
            if target not in resources:
                errors.append(f"{name}: {rule.reference} must be a Ref to a resource of this template")
                continue
            feeds = _inputs({key: value for key, value in (resources[target].get("Properties") or {}).items()
                             if key not in rule.except_properties})
            missing = sorted(_inputs([properties.get(key) for key in rule.properties]) - feeds)
            if missing:
                errors.append(f"{name}: a change to {missing} replaces it without changing {target} "
                              f"(add them to {target} outside {list(rule.except_properties)}; {rule.evidence})")
    return errors
