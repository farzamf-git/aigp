"""Machine-readable IAM requirement and application-extension contracts."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class IamPermissionRequirement:
    """Reusable permission intent owned by one AIGP capability."""

    ref: str
    harness: str
    description: str
    actions: tuple[str, ...]
    application: bool = False

    def __post_init__(self) -> None:
        # Consumer-owned requirements live in the extension and must not claim the harness namespace.
        if self.ref.startswith("harness.") == self.application:
            raise ValueError(
                "AIGP IAM requirement refs must start with 'harness.'; "
                "application requirement refs must not"
            )
        if not self.harness or not self.description or not self.actions:
            raise ValueError("AIGP IAM requirements need owner, description, and actions")
        if len(self.actions) != len(set(self.actions)):
            raise ValueError(f"duplicate actions in IAM requirement {self.ref}")


@dataclass(frozen=True, slots=True)
class IamRoleInventoryEntry:
    """One application role or role family and its permission ownership."""

    role_id: str
    role_name: str
    provisioner: str
    definition_source: str
    requirement_refs: tuple[str, ...] = ()
    application_actions: tuple[str, ...] = ()
    assumed_by: str | None = None
    part: str | None = None
    personas: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not all((self.role_id, self.role_name, self.provisioner, self.definition_source)):
            raise ValueError("IAM role inventory entries require id, name, provisioner, and source")
        if len(self.requirement_refs) != len(set(self.requirement_refs)):
            raise ValueError(f"duplicate requirement refs for IAM role {self.role_id}")
        if len(self.application_actions) != len(set(self.application_actions)):
            raise ValueError(f"duplicate application actions for IAM role {self.role_id}")


@dataclass(frozen=True, slots=True)
class IamRoleSource:
    """Application-owned source set containing additional IAM role definitions."""

    source_id: str
    provisioner: str
    paths: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.source_id or not self.provisioner or not self.paths:
            raise ValueError("IAM role sources require id, provisioner, and paths")
        if len(self.paths) != len(set(self.paths)):
            raise ValueError(f"duplicate paths in IAM role source {self.source_id}")
        if any(path.startswith("/") or ".." in path.split("/") for path in self.paths):
            raise ValueError("IAM role source paths must be repository-relative")


@dataclass(frozen=True, slots=True)
class IamManifest:
    """Combined reusable requirements and consumer-owned role inventory."""

    version: str
    requirements: tuple[IamPermissionRequirement, ...]
    roles: tuple[IamRoleInventoryEntry, ...]
    role_sources: tuple[IamRoleSource, ...] = ()

    def __post_init__(self) -> None:
        requirement_refs = [item.ref for item in self.requirements]
        role_ids = [item.role_id for item in self.roles]
        role_names = [item.role_name for item in self.roles]
        if len(requirement_refs) != len(set(requirement_refs)):
            raise ValueError("IAM manifest requirement refs must be unique")
        if len(role_ids) != len(set(role_ids)):
            raise ValueError("IAM manifest role ids must be unique")
        if len(role_names) != len(set(role_names)):
            raise ValueError("IAM manifest role names/patterns must be unique")
        source_ids = [item.source_id for item in self.role_sources]
        if len(source_ids) != len(set(source_ids)):
            raise ValueError("IAM manifest role source ids must be unique")
        known = set(requirement_refs)
        missing = sorted(
            {ref for role in self.roles for ref in role.requirement_refs if ref not in known}
        )
        if missing:
            raise ValueError(
                "IAM role inventory references unknown requirements: " + ", ".join(missing)
            )

    @property
    def requirement_by_ref(self) -> dict[str, IamPermissionRequirement]:
        return {item.ref: item for item in self.requirements}
