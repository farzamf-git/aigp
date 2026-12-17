"""Identity capability bridge for opaque STS source identity and session tags."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness_delivery.iam.contracts import AssumeRoleSessionRequest
from agentic_harness_delivery.iam.integrations.observability import WorkloadEvidenceRequirement


@dataclass(frozen=True, slots=True)
class IdentitySessionEvidence:
    """Opaque workload evidence suitable for STS session context."""

    source_identity_ref: str
    session_tags: tuple[tuple[str, str], ...]

    def __post_init__(self) -> None:
        if not self.source_identity_ref.startswith("opaque-"):
            raise ValueError("source_identity_ref must be an opaque-* correlation value")
        if len(self.session_tags) != len({key for key, _ in self.session_tags}):
            raise ValueError("session tag keys must be unique")


def simulation_context_from_identity(
    identity: IdentitySessionEvidence,
    requirement: WorkloadEvidenceRequirement | None = None,
) -> tuple[tuple[str, str, tuple[str, ...]], ...]:
    """Build IAM simulator context without exposing principal attributes."""

    requirement = requirement or WorkloadEvidenceRequirement()
    tags = dict(identity.session_tags)
    missing = set(requirement.required_session_tag_keys) - tags.keys()
    forbidden = set(requirement.forbidden_session_tag_keys) & tags.keys()
    if missing:
        raise ValueError(f"missing required opaque session tag keys: {sorted(missing)}")
    if forbidden:
        raise ValueError(f"forbidden session tag keys: {sorted(forbidden)}")
    context = [
        ("sts:SourceIdentity", "string", (identity.source_identity_ref,)),
        *(
            (f"aws:PrincipalTag/{key}", "string", (tags[key],))
            for key in requirement.required_session_tag_keys
        ),
    ]
    return tuple(context)


def assume_role_request_from_identity(
    *,
    role_arn: str,
    session_name: str,
    identity: IdentitySessionEvidence,
    requirement: WorkloadEvidenceRequirement | None = None,
    duration_seconds: int | None = None,
) -> AssumeRoleSessionRequest:
    """Create a concrete attributed STS request after enforcing tag policy."""

    requirement = requirement or WorkloadEvidenceRequirement()
    simulation_context_from_identity(identity, requirement)
    tags = dict(identity.session_tags)
    return AssumeRoleSessionRequest(
        role_arn=role_arn,
        session_name=session_name,
        source_identity=identity.source_identity_ref,
        session_tags=identity.session_tags,
        transitive_tag_keys=tuple(
            key for key in requirement.transitive_session_tag_keys if key in tags
        ),
        duration_seconds=duration_seconds,
    )
