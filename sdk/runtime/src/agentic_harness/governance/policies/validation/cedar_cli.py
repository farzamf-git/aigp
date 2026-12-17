"""Local Cedar validation against a generated AgentCore Gateway schema mirror."""

from __future__ import annotations

import json
import subprocess
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from agentic_harness.governance.policies.contracts import CedarPolicySpec, CedarPrincipalType


class CedarLocalValidationError(ValueError):
    """The official Cedar CLI rejected a local policy bundle or decision test."""


@dataclass(frozen=True)
class CedarCliReport:
    """Evidence returned by strict Cedar validation and decision tests."""

    version: str
    validation_output: str
    test_output: str


def render_gateway_cedar_schema(
    *,
    exact_actions: Sequence[str],
    action_groups: Mapping[str, Sequence[str]] | None = None,
    principal_types: Sequence[CedarPrincipalType] = (
        CedarPrincipalType.IAM,
        CedarPrincipalType.OAUTH,
    ),
    context_fields: Mapping[str, str] | None = None,
    action_context_fields: Mapping[str, Mapping[str, str]] | None = None,
) -> str:
    """Render a strict Gateway schema mirror with optional trusted input fields."""

    groups = action_groups or {}
    group_members: dict[str, tuple[str, ...]] = {
        str(group): tuple(dict.fromkeys(str(action) for action in actions))
        for group, actions in groups.items()
    }
    all_actions = tuple(
        dict.fromkeys(
            [
                *(str(action) for action in exact_actions),
                *(action for actions in group_members.values() for action in actions),
            ]
        )
    )
    if not all_actions:
        raise ValueError("the Gateway Cedar schema requires at least one action")

    principal_names = []
    for principal_type in principal_types:
        namespace, _, entity_name = principal_type.value.partition("::")
        if namespace != "AgentCore" or not entity_name:
            raise ValueError(f"unsupported AgentCore principal type: {principal_type.value}")
        principal_names.append(entity_name)
    applies_to = ", ".join(dict.fromkeys(principal_names))
    per_action_context = action_context_fields or {}

    parents_by_action: dict[str, list[str]] = {}
    for group, actions in group_members.items():
        _validate_cedar_identifier(group, label="action group")
        for action in actions:
            _validate_cedar_identifier(action, label="action")
            parents_by_action.setdefault(action, []).append(group)

    lines = [
        "namespace AgentCore {",
        "  entity IamEntity { id: String };",
        "  entity OAuthUser { id: String };",
        "  entity Gateway;",
    ]
    for group in sorted(group_members):
        lines.append(f'  action "{group}";')
    for action in all_actions:
        _validate_cedar_identifier(action, label="action")
        parents = parents_by_action.get(action, [])
        parent_clause = (
            " in [" + ", ".join(f'"{parent}"' for parent in parents) + "]" if parents else ""
        )
        lines.extend(
            [
                f'  action "{action}"{parent_clause} appliesTo {{',
                f"    principal: [{applies_to}],",
                "    resource: [Gateway],",
                "    context: "
                + _render_context_fields(per_action_context.get(action, context_fields or {})),
                "  };",
            ]
        )
    lines.append("}")
    return "\n".join(lines) + "\n"


def gateway_entity(
    entity_type: str,
    entity_id: str,
    *,
    attrs: Mapping[str, object] | None = None,
    parents: Sequence[tuple[str, str]] = (),
) -> dict:
    """Build one Cedar entity used by local decision tests."""

    return {
        "uid": {"type": entity_type, "id": entity_id},
        "attrs": dict(attrs or {}),
        "parents": [{"type": kind, "id": parent_id} for kind, parent_id in parents],
    }


def gateway_decision_test(
    *,
    name: str,
    principal_type: CedarPrincipalType,
    principal_id: str,
    action: str,
    gateway_arn: str,
    decision: str,
    reason: Sequence[str],
    action_groups: Sequence[str] = (),
    context: Mapping[str, object] | None = None,
) -> dict:
    """Build a Cedar CLI test for an exact Gateway authorization request."""

    if decision not in {"allow", "deny"}:
        raise ValueError("decision must be 'allow' or 'deny'")
    entities = [
        gateway_entity(
            principal_type.value,
            principal_id,
            attrs={"id": principal_id},
        ),
        gateway_entity(
            "AgentCore::Action",
            action,
            parents=tuple(("AgentCore::Action", group) for group in action_groups),
        ),
        *(gateway_entity("AgentCore::Action", group) for group in action_groups),
        gateway_entity("AgentCore::Gateway", gateway_arn),
    ]
    return {
        "name": name,
        "request": {
            "principal": f'{principal_type.value}::"{principal_id}"',
            "action": f'AgentCore::Action::"{action}"',
            "resource": f'AgentCore::Gateway::"{gateway_arn}"',
            "context": dict(context or {}),
        },
        "entities": entities,
        "decision": decision,
        "reason": list(reason),
        "num_errors": 0,
    }


def validate_cedar_bundle_locally(
    *,
    cedar_binary: str | Path,
    schema: str,
    policies: Sequence[CedarPolicySpec],
    tests: Sequence[Mapping[str, object]],
) -> CedarCliReport:
    """Run strict schema validation and authorization tests with Cedar CLI."""

    if not policies:
        raise ValueError("at least one Cedar policy is required")
    if not tests:
        raise ValueError("at least one Cedar decision test is required")
    binary = Path(cedar_binary)
    if not binary.is_file():
        raise CedarLocalValidationError(f"Cedar CLI not found: {binary}")

    statements = "\n\n".join(policy.statement for policy in policies) + "\n"
    with tempfile.TemporaryDirectory(prefix="agentic-cedar-") as directory:
        root = Path(directory)
        schema_path = root / "gateway.cedarschema"
        policy_path = root / "gateway.cedar"
        tests_path = root / "gateway-tests.json"
        schema_path.write_text(schema, encoding="utf-8")
        policy_path.write_text(statements, encoding="utf-8")
        tests_path.write_text(
            json.dumps(list(tests), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

        version = _run_cedar(binary, "--version")
        validation = _run_cedar(
            binary,
            "validate",
            "--schema",
            str(schema_path),
            "--policies",
            str(policy_path),
            "--deny-warnings",
            "--error-format",
            "plain",
        )
        test_output = _run_cedar(
            binary,
            "run-tests",
            "--schema",
            str(schema_path),
            "--policies",
            str(policy_path),
            "--tests",
            str(tests_path),
            "--error-format",
            "plain",
        )
    return CedarCliReport(
        version=version.strip(),
        validation_output=validation.strip(),
        test_output=test_output.strip(),
    )


def _run_cedar(binary: Path, *arguments: str) -> str:
    process = subprocess.run(
        [str(binary), *arguments],
        capture_output=True,
        text=True,
        timeout=60,
    )
    output = "\n".join(part.strip() for part in (process.stdout, process.stderr) if part.strip())
    if process.returncode:
        raise CedarLocalValidationError(
            f"Cedar CLI command failed ({' '.join(arguments[:1])}): {output}"
        )
    return output


def _validate_cedar_identifier(value: str, *, label: str) -> None:
    if not value or '"' in value or "\n" in value or "\r" in value:
        raise ValueError(f"{label} must be a non-empty safe Cedar identifier")


def _render_context_fields(fields: Mapping[str, str]) -> str:
    if not fields:
        return "{}"
    rendered = []
    for name, cedar_type in fields.items():
        if not name or not name.replace("_", "").isalnum():
            raise ValueError("Cedar context field names must be safe identifiers")
        if cedar_type not in {"String", "Long", "Boolean"}:
            raise ValueError("Cedar context field types must be String, Long, or Boolean")
        rendered.append(f"{name}: {cedar_type}")
    return "{ " + ", ".join(rendered) + " }"
