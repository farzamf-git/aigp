"""Run-time permissions per resource type: which requirement ref a type's run-time role needs, from which AWS page.

``run_time_permissions`` in the AIGP requirements manifest (``harness-permissions.yaml``) is application-neutral:
each entry names a resource type, optionally the configuration it applies to (``when``: a dotted property path
that must be set; ``credential``: a GatewayTarget's CredentialProviderType), the requirement ref, the resource the
actions act on and the AWS permission page and section. A consumer's role catalog says which of its roles is the
type's run-time role (``runtime_for``) and maps it to these refs.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentic_harness_delivery.iam.manifest.loader import (
    _decode_yaml,
    _load_yaml,
    _packaged_requirements_text,
)
from agentic_harness_delivery.iam.manifest.models import IamPermissionRequirement


@dataclass(frozen=True, slots=True)
class IamRunTimePermission:
    """One AWS permission-page section: what a resource type's run-time role needs, for which configuration."""

    resource_type: str
    requirement: str | None  # None: the page's configuration needs no run-time role action
    doc: str
    section: str
    when: str | None = None
    credential: str | None = None
    only_when: str | None = None
    resource: str | None = None
    resource_arn: str | None = None
    actions: tuple[str, ...] = ()  # the actions the page names, when fewer than the requirement's

    def __post_init__(self) -> None:
        if not self.resource_type.startswith("AWS::") or not self.section:
            raise ValueError("run-time permissions need an AWS resource type and a page section")
        if not self.doc.startswith("https://docs.aws.amazon.com/"):
            raise ValueError(f"run-time permission for {self.resource_type} must cite an AWS documentation page")
        if self.requirement is None and (self.resource or self.resource_arn):
            raise ValueError(f"run-time permission for {self.resource_type} without a requirement names no resource")


@dataclass(frozen=True, slots=True)
class RunTimeNeed:
    """One applicable entry for one resolved resource: its actions and the ARNs they act on (``None``: unresolved)."""

    permission: IamRunTimePermission
    actions: tuple[str, ...]
    resources: tuple[str | None, ...]


def load_run_time_permissions(path: str | Path | None = None) -> tuple[IamRunTimePermission, ...]:
    """The entries of the AIGP requirements manifest (the packaged one by default)."""
    body = _load_yaml(Path(path)) if path is not None else _decode_yaml(
        _packaged_requirements_text(), source="harness-permissions.yaml")
    requirements = {str(item["ref"]): {str(action) for action in item.get("actions", ())}
                    for item in body.get("requirements", ())}
    entries = tuple(IamRunTimePermission(**{key: tuple(str(action) for action in value) if key == "actions"
                                            else str(value) if value is not None else None
                                            for key, value in item.items()})
                    for item in body.get("run_time_permissions", ()))
    unknown = sorted({item.requirement for item in entries if item.requirement and item.requirement not in requirements})
    if unknown:
        raise ValueError("run-time permissions name unknown requirements: " + ", ".join(unknown))
    wider = sorted(f"{item.resource_type}:{action}" for item in entries for action in item.actions
                   if action not in requirements.get(item.requirement or "", {action}))
    if wider:
        raise ValueError("run-time permission actions outside their requirement: " + ", ".join(wider))
    return entries


def values_at(properties: Any, path: str) -> list[Any]:
    """Every value at a dotted path; ``*`` walks each item of a list."""
    found = [properties]
    for part in path.split("."):
        if part == "*":
            found = [item for value in found if isinstance(value, list) for item in value]
        else:
            found = [value[part] for value in found if isinstance(value, Mapping) and part in value]
    return found


def credential_types(properties: Mapping[str, Any]) -> set[str]:
    return {str(item.get("CredentialProviderType")) for item in properties.get("CredentialProviderConfigurations") or ()
            if isinstance(item, Mapping)}


def applies(permission: IamRunTimePermission, properties: Mapping[str, Any], conditions: Iterable[str] = ()) -> bool:
    if permission.only_when and permission.only_when not in set(conditions):
        return False
    if permission.when and not values_at(properties, permission.when):
        return False
    return not permission.credential or permission.credential in credential_types(properties)


def run_time_needs(permissions: Iterable[IamRunTimePermission], requirements: Mapping[str, IamPermissionRequirement],
                   resource_type: str, properties: Mapping[str, Any], *, account: str, region: str,
                   partition: str = "aws", conditions: Iterable[str] = ()) -> list[RunTimeNeed]:
    """The entries with a requirement that apply to one resolved resource, each with the ARNs its actions act on:
    each value of ``resource`` (in its ``resource_arn`` format when it is not an ARN yet), ``None`` for a value the
    properties do not resolve, ``"*"`` for an entry without a resource (List APIs). ``conditions`` are the
    ``only_when`` conditions that hold (none by default: a gate never demands them)."""
    needs = []
    for item in permissions:
        if item.resource_type != resource_type or item.requirement is None or not applies(item, properties, conditions):
            continue
        actions = item.actions or requirements[item.requirement].actions
        if not item.resource:
            needs.append(RunTimeNeed(item, actions, ("*",)))
            continue
        resolved = []
        for value in values_at(properties, item.resource) or [None]:
            if not isinstance(value, str) or "*" in value:
                resolved.append(None)
            elif value.startswith("arn:") or not item.resource_arn:
                resolved.append(value)
            else:
                resolved.append(item.resource_arn.replace("${Partition}", partition).replace("${Region}", region)
                                .replace("${Account}", account).replace("${Value}", value))
        needs.append(RunTimeNeed(item, actions, tuple(resolved)))
    return needs
