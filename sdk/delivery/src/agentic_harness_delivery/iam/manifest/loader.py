"""Load separated AIGP and application IAM YAML manifests."""

from __future__ import annotations

from collections.abc import Mapping
from importlib import resources
from pathlib import Path
from typing import Any

from agentic_harness_delivery.iam.manifest.models import (
    IamManifest,
    IamPermissionRequirement,
    IamRoleInventoryEntry,
    IamRoleSource,
)


def _decode_yaml(content: str, *, source: str) -> Mapping[str, Any]:
    try:
        import yaml
    except ImportError as exc:
        raise RuntimeError("PyYAML is required to load IAM YAML manifests") from exc
    value = yaml.safe_load(content)
    if not isinstance(value, Mapping):
        raise ValueError(f"IAM manifest {source} must contain a YAML object")
    return value


def _load_yaml(path: Path) -> Mapping[str, Any]:
    return _decode_yaml(path.read_text(encoding="utf-8"), source=str(path))


def load_iam_manifest(
    harness_requirements_path: str | Path,
    application_extension_path: str | Path,
) -> IamManifest:
    """Compose reusable permission requirements with one application's roles."""

    harness_path = Path(harness_requirements_path)
    application_path = Path(application_extension_path)
    harness = _load_yaml(harness_path)
    application = _load_yaml(application_path)
    return _compose_manifest(harness, application)


def load_packaged_iam_manifest(
    application_extension_path: Path | None = None,
) -> IamManifest:
    """Load bundled AIGP requirements and an optional consumer extension."""

    harness = _decode_yaml(
        _packaged_requirements_text(),
        source="agentic_harness_delivery:_resources/iam/harness-permissions.yaml",
    )
    application: Mapping[str, Any] = {}
    if application_extension_path is not None:
        application = _load_yaml(application_extension_path)
    return _compose_manifest(harness, application)


def _packaged_requirements_text() -> str:
    resource = resources.files("agentic_harness_delivery").joinpath(
        "_resources", "iam", "harness-permissions.yaml"
    )
    if resource.is_file():
        return resource.read_text(encoding="utf-8")
    for parent in Path(__file__).resolve().parents:
        source = parent / "blueprints" / "delivery" / "iam" / "manifests" / "harness-permissions.yaml"
        if source.is_file():
            return source.read_text(encoding="utf-8")
    raise FileNotFoundError(
        "installed Delivery SDK does not contain its canonical IAM requirements"
    )


def _compose_manifest(
    harness: Mapping[str, Any],
    application: Mapping[str, Any],
) -> IamManifest:
    requirements = tuple(
        IamPermissionRequirement(
            ref=str(item["ref"]),
            harness=str(item["harness"]),
            description=str(item["description"]),
            actions=tuple(str(action) for action in item.get("actions", ())),
            application=application_owned,
        )
        for application_owned, source in ((False, harness), (True, application))
        for item in source.get("requirements", ())
    )
    roles = tuple(
        IamRoleInventoryEntry(
            role_id=str(item["id"]),
            role_name=str(item["name"]),
            provisioner=str(item["provisioner"]),
            definition_source=str(item["definition_source"]),
            requirement_refs=tuple(str(ref) for ref in item.get("requirements", ())),
            application_actions=tuple(
                str(action) for action in item.get("application_actions", ())
            ),
            assumed_by=str(item["assumed_by"]) if item.get("assumed_by") else None,
            part=str(item["part"]) if item.get("part") else None,
            personas=tuple(str(persona) for persona in item.get("personas", ())),
        )
        for item in application.get("roles", ())
    )
    role_sources = tuple(
        IamRoleSource(
            source_id=str(item["id"]),
            provisioner=str(item["provisioner"]),
            paths=tuple(str(path) for path in item.get("paths", ())),
        )
        for item in application.get("role_sources", ())
    )
    return IamManifest(
        version=str(application.get("version") or harness.get("version") or "1"),
        requirements=requirements,
        roles=roles,
        role_sources=role_sources,
    )
