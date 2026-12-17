"""Compile and audit a complete desired IAM inventory."""

from __future__ import annotations

import fnmatch
import glob
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from agentic_harness_delivery.iam.contracts import RoleSpec, deep_thaw_json
from agentic_harness_delivery.iam.manifest.models import IamManifest, IamRoleInventoryEntry

_IAM_PRINCIPAL_ACCOUNT = re.compile(r"^arn:[^:]+:iam::(?P<account_id>\d{12}):")


def _actions(role: RoleSpec) -> tuple[str, ...]:
    actions: set[str] = set()
    for statement in role.policy_statements:
        value = statement.get("Action", ())
        if isinstance(value, str):
            actions.add(value)
        else:
            actions.update(str(item) for item in value)
    return tuple(sorted(actions))


def _entry_for_role(manifest: IamManifest, role_name: str) -> IamRoleInventoryEntry | None:
    exact = next((item for item in manifest.roles if item.role_name == role_name), None)
    if exact is not None:
        return exact
    matches = [item for item in manifest.roles if fnmatch.fnmatchcase(role_name, item.role_name)]
    if len(matches) > 1:
        raise ValueError(f"IAM role {role_name!r} matches multiple manifest entries")
    return matches[0] if matches else None


def _trust_principal_matches(declared: str, actual: str) -> bool:
    """Compare trust principals with one bounded account-id placeholder."""

    if "{account_id}" not in declared:
        return declared == actual
    if declared.count("{account_id}") != 1:
        return False
    match = _IAM_PRINCIPAL_ACCOUNT.match(actual)
    if match is None:
        return False
    return declared.format(account_id=match.group("account_id")) == actual


def audit_role_catalog(manifest: IamManifest, roles: Iterable[RoleSpec]) -> tuple[str, ...]:
    """Return deterministic catalog/ownership gaps without contacting AWS."""

    requirements = manifest.requirement_by_ref
    findings: list[str] = []
    seen_entries: set[str] = set()
    for role in roles:
        entry = _entry_for_role(manifest, role.name)
        if entry is None:
            findings.append(f"untracked-role:{role.name}")
            continue
        seen_entries.add(entry.role_id)
        if entry.assumed_by and not _trust_principal_matches(
            entry.assumed_by,
            role.assumed_by,
        ):
            findings.append(f"trust-mismatch:{role.name}:{entry.assumed_by}!={role.assumed_by}")
        allowed = set(entry.application_actions)
        for ref in entry.requirement_refs:
            allowed.update(requirements[ref].actions)
        for action in _actions(role):
            if not any(fnmatch.fnmatchcase(action, pattern) for pattern in allowed):
                findings.append(f"unowned-action:{role.name}:{action}")
    expected_python = {
        item.role_id
        for item in manifest.roles
        if item.provisioner == "agentic_harness_delivery.iam"
    }
    for role_id in sorted(expected_python - seen_entries):
        findings.append(f"missing-catalog-role:{role_id}")
    return tuple(sorted(findings))


def _intrinsic_key(tag_suffix: str) -> str:
    return "Ref" if tag_suffix == "Ref" else f"Fn::{tag_suffix}"


def _load_cloudformation(path: Path) -> dict[str, Any]:
    try:
        import yaml
    except ImportError as exc:
        raise RuntimeError("PyYAML is required to compile CloudFormation IAM roles") from exc

    class CloudFormationLoader(yaml.SafeLoader):
        pass

    def construct_intrinsic(
        loader: yaml.SafeLoader,
        tag_suffix: str,
        node: yaml.Node,
    ) -> dict[str, Any]:
        if isinstance(node, yaml.ScalarNode):
            value = loader.construct_scalar(node)
        elif isinstance(node, yaml.SequenceNode):
            value = loader.construct_sequence(node)
        else:
            value = loader.construct_mapping(node)
        return {_intrinsic_key(tag_suffix): value}

    CloudFormationLoader.add_multi_constructor("!", construct_intrinsic)
    value = yaml.load(path.read_text(encoding="utf-8"), Loader=CloudFormationLoader)
    if not isinstance(value, dict):
        raise ValueError(f"CloudFormation template {path} must contain an object")
    return value


_POLICY_TYPES = frozenset({"AWS::IAM::Policy", "AWS::IAM::RolePolicy", "AWS::IAM::ManagedPolicy"})


def _branches(value: Any) -> list[Any]:
    """Expand Fn::If into both branches and drop AWS::NoValue, so every possible grant is seen."""

    if isinstance(value, dict) and set(value) == {"Fn::If"} and isinstance(value["Fn::If"], list):
        return [item for branch in value["Fn::If"][1:] for item in _branches(branch)]
    if value == {"Ref": "AWS::NoValue"} or value is None:
        return []
    if isinstance(value, list):
        return [item for entry in value for item in _branches(entry)]
    return [value]


def _ref(value: Any) -> str | None:
    return value.get("Ref") if isinstance(value, dict) and isinstance(value.get("Ref"), str) else None


def _document_statements(document: Any) -> list[dict[str, Any]]:
    if not isinstance(document, dict):
        return []
    return [item for item in _branches(document.get("Statement", [])) if isinstance(item, dict)]


def cloudformation_role_statements(resources: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Every identity-policy statement that can reach each template role, all condition branches.

    Covers inline ``Policies`` plus ``AWS::IAM::Policy``/``RolePolicy``/``ManagedPolicy`` resources
    attached through ``Roles``, ``RoleName`` or ``ManagedPolicyArns``. Permissions boundaries are
    ceilings, not grants, and are not included.
    """

    roles = {
        name: body
        for name, body in resources.items()
        if isinstance(body, dict) and body.get("Type") == "AWS::IAM::Role"
    }
    statements: dict[str, list[dict[str, Any]]] = {name: [] for name in roles}
    for name, body in roles.items():
        properties = body.get("Properties", {})
        properties = properties if isinstance(properties, dict) else {}
        for policy in _branches(properties.get("Policies", [])):
            if isinstance(policy, dict):
                statements[name].extend(_document_statements(policy.get("PolicyDocument")))
        for arn in _branches(properties.get("ManagedPolicyArns", [])):
            target = resources.get(_ref(arn) or "")
            if isinstance(target, dict) and target.get("Type") == "AWS::IAM::ManagedPolicy":
                statements[name].extend(
                    _document_statements(target.get("Properties", {}).get("PolicyDocument"))
                )
    for body in resources.values():
        if not isinstance(body, dict) or body.get("Type") not in _POLICY_TYPES:
            continue
        properties = body.get("Properties", {})
        properties = properties if isinstance(properties, dict) else {}
        targets = {_ref(item) for item in _branches(properties.get("Roles", []))}
        targets.add(_ref(properties.get("RoleName")))
        for target in sorted(item for item in targets if item in statements):
            statements[target].extend(_document_statements(properties.get("PolicyDocument")))
    return statements


def statement_actions(statement: dict[str, Any]) -> tuple[str, ...]:
    return tuple(str(item) for item in _branches(statement.get("Action", [])))


def _allowed_actions(statements: Iterable[dict[str, Any]]) -> set[str]:
    return {
        action
        for statement in statements
        if statement.get("Effect", "Allow") == "Allow"
        for action in statement_actions(statement)
    }


def _grant_findings(
    owner: IamRoleInventoryEntry,
    manifest: IamManifest,
    definition_source: str,
    used: set[str],
) -> list[str]:
    """Unowned actions plus catalog grants this role never uses (both directions)."""

    requirements = manifest.requirement_by_ref
    allowed = set(owner.application_actions)
    for ref in owner.requirement_refs:
        allowed.update(requirements[ref].actions)
    findings = [
        f"unowned-action:{definition_source}:{action}"
        for action in sorted(used)
        if not any(fnmatch.fnmatchcase(action, pattern) for pattern in allowed)
    ]
    for ref in owner.requirement_refs:
        if not any(
            fnmatch.fnmatchcase(action, pattern)
            for pattern in requirements[ref].actions
            for action in used
        ):
            findings.append(f"unused-requirement:{definition_source}:{ref}")
    for pattern in owner.application_actions:
        if not any(fnmatch.fnmatchcase(action, pattern) for action in used):
            findings.append(f"unused-application-action:{definition_source}:{pattern}")
    return findings


def _cloudformation_roles(
    manifest: IamManifest,
    *,
    source_root: Path,
) -> tuple[list[dict[str, Any]], list[str]]:
    compiled: list[dict[str, Any]] = []
    findings: list[str] = []
    matched_entries: set[str] = set()
    root = source_root.resolve()
    for source in manifest.role_sources:
        if source.provisioner != "cloudformation":
            findings.append(f"unsupported-role-source:{source.source_id}:{source.provisioner}")
            continue
        matched_paths: set[Path] = set()
        for pattern in source.paths:
            matched_paths.update(Path(path) for path in glob.glob(str(root / pattern)))
        if not matched_paths:
            findings.append(f"empty-role-source:{source.source_id}")
            continue
        for path in sorted(matched_paths):
            resolved = path.resolve()
            if not resolved.is_relative_to(root):
                findings.append(f"role-source-outside-root:{source.source_id}:{path}")
                continue
            try:
                document = _load_cloudformation(resolved)
            except (OSError, ValueError, RuntimeError) as error:
                findings.append(f"role-source-invalid:{source.source_id}:{path}:{error}")
                continue
            resources = document.get("Resources", {})
            if not isinstance(resources, dict):
                findings.append(f"role-source-resources-invalid:{source.source_id}:{path}")
                continue
            role_statements = cloudformation_role_statements(resources)
            for logical_id, resource in sorted(resources.items()):
                if not isinstance(resource, dict) or resource.get("Type") != "AWS::IAM::Role":
                    continue
                properties = resource.get("Properties", {})
                if not isinstance(properties, dict):
                    findings.append(f"role-properties-invalid:{path}:{logical_id}")
                    continue
                inline_policies = properties.get("Policies", [])
                definition_source = f"{path.relative_to(root)}#Resources.{logical_id}"
                ownership = [
                    item
                    for item in manifest.roles
                    if item.provisioner == "cloudformation"
                    and item.definition_source == definition_source
                ]
                if len(ownership) > 1:
                    findings.append(f"duplicate-role-ownership:{definition_source}")
                    owner = None
                elif not ownership:
                    findings.append(f"unowned-cloudformation-role:{definition_source}")
                    owner = None
                else:
                    owner = ownership[0]
                used = _allowed_actions(role_statements[logical_id])
                if owner is not None:
                    matched_entries.add(owner.role_id)
                    findings.extend(_grant_findings(owner, manifest, definition_source, used))
                compiled.append(
                    {
                        "id": owner.role_id if owner is not None else f"{path.stem}.{logical_id}",
                        "logical_id": logical_id,
                        "name": properties.get("RoleName", {"Fn::Generated": logical_id}),
                        "provisioner": source.provisioner,
                        "definition_source": definition_source,
                        "requirements": (list(owner.requirement_refs) if owner is not None else []),
                        "part": owner.part if owner is not None else None,
                        "personas": list(owner.personas) if owner is not None else [],
                        "resolved": True,
                        "trust_policy": properties.get("AssumeRolePolicyDocument"),
                        "permissions_boundary": properties.get("PermissionsBoundary"),
                        "managed_policy_arns": properties.get("ManagedPolicyArns", []),
                        "inline_policies": inline_policies,
                        "actions": sorted(used),
                    }
                )
    expected_entries = {
        item.role_id for item in manifest.roles if item.provisioner == "cloudformation"
    }
    for role_id in sorted(expected_entries - matched_entries):
        findings.append(f"missing-cloudformation-role:{role_id}")
    if manifest.role_sources and not compiled and not findings:
        findings.append("no-cloudformation-roles-discovered")
    return compiled, findings


def compiled_manifest_document(
    manifest: IamManifest,
    roles: Iterable[RoleSpec],
    *,
    source_root: str | Path | None = None,
    application_name: str = "application",
) -> dict[str, Any]:
    """Render separated AIGP requirements and exact application IAM roles."""

    if not application_name or not application_name.replace("-", "").replace("_", "").isalnum():
        raise ValueError("application_name must be a non-empty identifier")
    role_specs = {role.name: role for role in roles}
    compiled_python: list[dict[str, Any]] = []
    for entry in manifest.roles:
        matched = [
            role
            for name, role in role_specs.items()
            if name == entry.role_name or fnmatch.fnmatchcase(name, entry.role_name)
        ]
        if not matched:
            compiled_python.append(
                {
                    "id": entry.role_id,
                    "name": entry.role_name,
                    "provisioner": entry.provisioner,
                    "definition_source": entry.definition_source,
                    "requirements": list(entry.requirement_refs),
                    "resolved": False,
                }
            )
            continue
        for role in matched:
            compiled_python.append(
                {
                    "id": entry.role_id,
                    "name": role.name,
                    "provisioner": entry.provisioner,
                    "definition_source": entry.definition_source,
                    "requirements": list(entry.requirement_refs),
                    "resolved": True,
                    "assumed_by": role.assumed_by,
                    "trust_principal_type": role.trust_principal_type.value,
                    "trust_actions": [item.value for item in role.trust_actions],
                    "permissions_boundary_arn": role.permissions_boundary_arn,
                    "managed_policy_arns": list(role.managed_policy_arns),
                    "policy_statements": [
                        deep_thaw_json(statement) for statement in role.policy_statements
                    ],
                    "tags": dict(role.tags),
                }
            )
    cloudformation_roles: list[dict[str, Any]] = []
    source_findings: list[str] = []
    if manifest.role_sources:
        if source_root is None:
            source_findings.append("role-source-root-required")
        else:
            cloudformation_roles, source_findings = _cloudformation_roles(
                manifest,
                source_root=Path(source_root),
            )
    requirements = [
        {
            "ref": item.ref,
            "harness": item.harness,
            "description": item.description,
            "actions": list(item.actions),
        }
        for item in manifest.requirements
    ]
    return {
        "schema": "agentic.iam.compiled-manifest@v1",
        "version": manifest.version,
        "harness": {"permission_requirements": requirements},
        application_name: {
            "python_roles": compiled_python,
            "cloudformation_roles": cloudformation_roles,
        },
        "audit_findings": sorted(
            [*audit_role_catalog(manifest, role_specs.values()), *source_findings]
        ),
    }
