"""Immutable IAM role, policy, validation, STS, planning, and simulation contracts."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import Any

_SOURCE_IDENTITY_PATTERN = re.compile(r"^(?!aws:)[A-Za-z0-9_+=,.@-]{2,64}$")


def deep_freeze_json(value: Any) -> Any:
    """Recursively freeze JSON-compatible values after rejecting unsafe objects."""

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        frozen: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError("JSON policy object keys must be strings")
            frozen[key] = deep_freeze_json(item)
        return MappingProxyType(frozen)
    if isinstance(value, (list, tuple)):
        return tuple(deep_freeze_json(item) for item in value)
    raise TypeError(f"policy structures must contain JSON-compatible values, got {type(value)!r}")


def deep_thaw_json(value: Any) -> Any:
    """Return a mutable JSON-compatible copy of a frozen contract value."""

    if isinstance(value, Mapping):
        return {key: deep_thaw_json(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [deep_thaw_json(item) for item in value]
    return value


class TrustPrincipalType(StrEnum):
    """IAM trust-policy principal kinds."""

    SERVICE = "Service"
    AWS = "AWS"
    FEDERATED = "Federated"


class TrustAction(StrEnum):
    """Explicit STS operations allowed by a trust statement."""

    ASSUME_ROLE = "sts:AssumeRole"
    ASSUME_ROLE_WITH_WEB_IDENTITY = "sts:AssumeRoleWithWebIdentity"
    ASSUME_ROLE_WITH_SAML = "sts:AssumeRoleWithSAML"
    SET_SOURCE_IDENTITY = "sts:SetSourceIdentity"
    TAG_SESSION = "sts:TagSession"


@dataclass(frozen=True, slots=True)
class TrustCondition:
    """One explicit trust-policy condition."""

    operator: str
    key: str
    values: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.operator or not self.key or not self.values:
            raise ValueError("trust condition operator, key, and values are required")
        if len(self.values) != len(set(self.values)):
            raise ValueError("trust condition values must be unique")


@dataclass(frozen=True)
class RoleSpec:
    """One application-supplied role and its desired inline policy.

    The platform owns this portable contract, not the application's role catalog.
    An empty ``policy_statements`` list is a documented placeholder and is not
    provisioned.
    """

    name: str
    assumed_by: str
    description: str
    policy_statements: tuple[Mapping[str, Any], ...] = field(default_factory=tuple)
    path: str = "/"
    maximum_session_seconds: int | None = None
    tags: tuple[tuple[str, str], ...] = ()
    trust_principal_type: TrustPrincipalType = TrustPrincipalType.SERVICE
    trust_actions: tuple[TrustAction, ...] = (TrustAction.ASSUME_ROLE,)
    trust_conditions: tuple[TrustCondition, ...] = ()
    source_arn_patterns: tuple[str, ...] = ()
    require_source_identity: bool = False
    source_identity_pattern: str = "opaque-*"
    allowed_session_tag_keys: tuple[str, ...] = ()
    transitive_session_tag_keys: tuple[str, ...] = ()
    permissions_boundary_arn: str | None = None
    owned_permissions_boundary_arns: tuple[str, ...] = ()
    remove_owned_permissions_boundary: bool = False
    managed_policy_arns: tuple[str, ...] = ()
    owned_managed_policy_arns: tuple[str, ...] = ()
    owned_inline_policy_prefix: str | None = None
    owned_tag_prefixes: tuple[str, ...] = ("agentic:",)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("role name is required")
        if not self.assumed_by.strip():
            raise ValueError("role trust principal is required")
        if not self.path.startswith("/") or not self.path.endswith("/"):
            raise ValueError("role path must start and end with '/'")
        if self.maximum_session_seconds is not None and not (
            3_600 <= self.maximum_session_seconds <= 43_200
        ):
            raise ValueError("maximum_session_seconds must be between 3600 and 43200")
        if len(self.tags) != len({key for key, _ in self.tags}):
            raise ValueError("role tag keys must be unique")
        frozen_statements = tuple(deep_freeze_json(item) for item in self.policy_statements)
        object.__setattr__(self, "policy_statements", frozen_statements)
        if not self.trust_actions or len(self.trust_actions) != len(set(self.trust_actions)):
            raise ValueError("trust actions must be non-empty and unique")
        base_actions = {
            TrustAction.ASSUME_ROLE,
            TrustAction.ASSUME_ROLE_WITH_WEB_IDENTITY,
            TrustAction.ASSUME_ROLE_WITH_SAML,
        }
        selected = base_actions & set(self.trust_actions)
        if len(selected) != 1:
            raise ValueError("trust actions require exactly one STS assumption mechanism")
        mechanism = next(iter(selected))
        if self.trust_principal_type is TrustPrincipalType.FEDERATED and mechanism not in {
            TrustAction.ASSUME_ROLE_WITH_WEB_IDENTITY,
            TrustAction.ASSUME_ROLE_WITH_SAML,
        }:
            raise ValueError("federated trust requires web-identity or SAML assumption")
        if self.trust_principal_type is not TrustPrincipalType.FEDERATED and mechanism is not (
            TrustAction.ASSUME_ROLE
        ):
            raise ValueError("service/AWS trust requires sts:AssumeRole")
        if (
            self.require_source_identity
            and TrustAction.SET_SOURCE_IDENTITY not in self.trust_actions
        ):
            raise ValueError("source identity enforcement requires sts:SetSourceIdentity")
        if self.require_source_identity:
            if (
                not self.source_identity_pattern
                or len(self.source_identity_pattern) > 256
                or self.source_identity_pattern.startswith("aws:")
            ):
                raise ValueError("source_identity_pattern must be a safe non-AWS IAM glob")
        if self.allowed_session_tag_keys and TrustAction.TAG_SESSION not in self.trust_actions:
            raise ValueError("session tag allowlists require sts:TagSession")
        if not set(self.transitive_session_tag_keys) <= set(self.allowed_session_tag_keys):
            raise ValueError("transitive session tags must be allowed session tags")
        for label, values in (
            ("source ARN patterns", self.source_arn_patterns),
            ("owned permissions boundaries", self.owned_permissions_boundary_arns),
            ("managed policies", self.managed_policy_arns),
            ("owned managed policies", self.owned_managed_policy_arns),
            ("owned tag prefixes", self.owned_tag_prefixes),
        ):
            if len(values) != len(set(values)):
                raise ValueError(f"{label} must be unique")
        if not set(self.managed_policy_arns) <= set(self.owned_managed_policy_arns):
            raise ValueError("desired managed policies must be explicitly owned")
        if self.permissions_boundary_arn and not self.permissions_boundary_arn.startswith("arn:"):
            raise ValueError("permissions_boundary_arn must be an ARN")
        if self.permissions_boundary_arn and (
            self.permissions_boundary_arn not in self.owned_permissions_boundary_arns
        ):
            raise ValueError("desired permissions boundary must be explicitly owned")
        if self.remove_owned_permissions_boundary and self.permissions_boundary_arn is not None:
            raise ValueError("boundary removal cannot also declare a desired boundary")
        if self.remove_owned_permissions_boundary and not self.owned_permissions_boundary_arns:
            raise ValueError("boundary removal requires an explicit owned-boundary allowlist")
        if self.owned_inline_policy_prefix is not None and not (
            1 <= len(self.owned_inline_policy_prefix) <= 128
        ):
            raise ValueError("owned_inline_policy_prefix must contain 1-128 characters")
        condition_keys = {(item.operator, item.key) for item in self.trust_conditions}
        if len(condition_keys) != len(self.trust_conditions):
            raise ValueError("trust condition operator/key pairs must be unique")

    @property
    def inline_policy_prefix(self) -> str:
        """Return the explicit namespace owned by this role catalog entry."""

        return self.owned_inline_policy_prefix or f"{self.name}-"


@dataclass(frozen=True, slots=True)
class ManagedPolicyAttachment:
    """One managed policy attached to a role."""

    arn: str
    name: str | None = None


@dataclass(frozen=True)
class RoleSnapshot:
    """Observed AWS state used by the pure diff planner."""

    name: str
    arn: str
    trust_policy: Mapping[str, Any]
    inline_policies: tuple[tuple[str, Mapping[str, Any]], ...] = ()
    managed_policies: tuple[ManagedPolicyAttachment, ...] = ()
    description: str = ""
    path: str = "/"
    maximum_session_seconds: int | None = None
    tags: tuple[tuple[str, str], ...] = ()
    permissions_boundary_arn: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "trust_policy", deep_freeze_json(self.trust_policy))
        object.__setattr__(
            self,
            "inline_policies",
            tuple((name, deep_freeze_json(document)) for name, document in self.inline_policies),
        )


class IamChangeKind(StrEnum):
    """Kinds of convergent IAM changes."""

    CREATE = "create"
    UPDATE_TRUST = "update_trust"
    UPDATE_INLINE_POLICY = "update_inline_policy"
    UPDATE_MANAGED_POLICIES = "update_managed_policies"
    UPDATE_PERMISSIONS_BOUNDARY = "update_permissions_boundary"
    UPDATE_METADATA = "update_metadata"
    DELETE = "delete"
    NO_CHANGE = "no_change"


@dataclass(frozen=True, slots=True)
class IamChange:
    """One explainable planned IAM change."""

    role_name: str
    kind: IamChangeKind
    reason: str


@dataclass(frozen=True, slots=True)
class IamPlan:
    """An immutable catalog diff and its validation findings."""

    changes: tuple[IamChange, ...]
    findings: tuple[IamFinding, ...] = ()

    @property
    def has_errors(self) -> bool:
        """Return whether any finding blocks application."""

        return any(item.severity is IamFindingSeverity.ERROR for item in self.findings)


class IamFindingSeverity(StrEnum):
    """Severity of a least-privilege or policy-correctness finding."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True, slots=True)
class IamFinding:
    """One content-free, actionable policy validation finding."""

    code: str
    severity: IamFindingSeverity
    role_name: str
    statement_id: str
    message: str
    remediation: str


@dataclass(frozen=True, slots=True)
class PolicySimulationRequest:
    """One bounded IAM principal-policy simulation."""

    policy_source_arn: str | None
    actions: tuple[str, ...]
    resources: tuple[str, ...]
    context_entries: tuple[tuple[str, str, tuple[str, ...]], ...] = ()
    permissions_boundary_policy_documents: tuple[Mapping[str, Any], ...] = ()
    ordered_organization_policy_documents: tuple[tuple[Mapping[str, Any], ...], ...] = ()

    def __post_init__(self) -> None:
        if self.policy_source_arn is not None and not self.policy_source_arn.startswith("arn:"):
            raise ValueError("policy_source_arn must be an ARN")
        if not self.actions or not self.resources:
            raise ValueError("simulation requires actions and resources")
        if "*" in self.actions:
            raise ValueError("simulation actions must be explicit")
        object.__setattr__(
            self,
            "permissions_boundary_policy_documents",
            tuple(
                deep_freeze_json(document)
                for document in self.permissions_boundary_policy_documents
            ),
        )
        object.__setattr__(
            self,
            "ordered_organization_policy_documents",
            tuple(
                tuple(deep_freeze_json(document) for document in level)
                for level in self.ordered_organization_policy_documents
            ),
        )
        if len(self.ordered_organization_policy_documents) > 7:
            raise ValueError("IAM simulation supports at most seven ordered organization policies")
        if any(not level for level in self.ordered_organization_policy_documents):
            raise ValueError("organization simulation levels must not be empty")


class PolicySimulationDecision(StrEnum):
    """Normalized IAM simulator decision."""

    ALLOWED = "allowed"
    IMPLICIT_DENY = "implicit_deny"
    EXPLICIT_DENY = "explicit_deny"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class PolicySimulationEvidence:
    """Sanitized simulator evidence for one action/resource pair."""

    action_ref: str
    resource_ref: str
    decision: PolicySimulationDecision
    missing_context_keys: tuple[str, ...] = ()
    boundary_allowed: bool | None = None
    organizations_allowed: bool | None = None
    error_code: str | None = None

    @property
    def action(self) -> str:
        """Compatibility alias for the bounded action reference."""

        return self.action_ref

    @property
    def resource(self) -> str:
        """Compatibility alias for the bounded resource reference."""

        return self.resource_ref


@dataclass(frozen=True, slots=True)
class PolicySimulationExpectation:
    """Expected decision for one action/resource pair."""

    action: str
    resource: str
    decision: PolicySimulationDecision


@dataclass(frozen=True, slots=True)
class RoleSimulationPlan:
    """Pre/post mutation simulation matrix for one role."""

    requests: tuple[PolicySimulationRequest, ...]
    expected: tuple[PolicySimulationExpectation, ...]

    def __post_init__(self) -> None:
        if not self.requests:
            raise ValueError("role simulation plans require at least one request")
        if any(request.policy_source_arn is not None for request in self.requests):
            raise ValueError("role apply simulation plans must not embed a principal ARN")
        if not self.expected:
            raise ValueError("role simulation plans require expected decisions")


class AwsPolicyType(StrEnum):
    """Access Analyzer policy-validation modes used by the platform."""

    IDENTITY_POLICY = "IDENTITY_POLICY"
    TRUST_POLICY = "RESOURCE_POLICY"


@dataclass(frozen=True, slots=True)
class AwsPolicyValidationFinding:
    """Sanitized Access Analyzer finding."""

    finding_type: str
    issue_code: str
    learn_more_link: str | None = None
    locations: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AwsCustomPolicyCheckResult:
    """One Access Analyzer custom policy check; anything but an exact ``PASS`` fails closed."""

    check: str
    passed: bool
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AssumeRoleSessionRequest:
    """Explicit STS role-session request with opaque attribution evidence."""

    role_arn: str
    session_name: str
    source_identity: str
    session_tags: tuple[tuple[str, str], ...] = ()
    transitive_tag_keys: tuple[str, ...] = ()
    duration_seconds: int | None = None
    external_id: str | None = None

    def __post_init__(self) -> None:
        if not self.role_arn.startswith("arn:"):
            raise ValueError("role_arn must be an ARN")
        if not _SOURCE_IDENTITY_PATTERN.fullmatch(self.source_identity):
            raise ValueError("source_identity must be an opaque STS-safe 2-64 character value")
        if not 2 <= len(self.session_name) <= 64:
            raise ValueError("session_name must contain 2-64 characters")
        if len(self.session_tags) != len({key for key, _ in self.session_tags}):
            raise ValueError("session tag keys must be unique")
        if not set(self.transitive_tag_keys) <= {key for key, _ in self.session_tags}:
            raise ValueError("transitive tags must be present in session_tags")
        if self.duration_seconds is not None and not 900 <= self.duration_seconds <= 43_200:
            raise ValueError("duration_seconds must be between 900 and 43200")


@dataclass(frozen=True, slots=True)
class AssumedRoleSession:
    """STS credentials returned to a caller; never suitable for exported evidence."""

    access_key_id: str
    secret_access_key: str
    session_token: str
    expiration: Any
    assumed_role_arn: str
    source_identity: str
