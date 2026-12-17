"""Structural ports; integrations are injected without reverse dependencies."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from agentic_harness_delivery.deployment.contracts.evidence import LifecycleEvidence
from agentic_harness_delivery.deployment.contracts.plans import (
    DeploymentPlan,
    LifecycleAction,
    TeardownPlan,
)
from agentic_harness_delivery.deployment.contracts.resources import ResourceInventory, ResourceRef

if TYPE_CHECKING:
    from agentic_harness_delivery.deployment.cleanup.protocols import CleanupContext, CleanupResult

_ACCOUNT_ID = re.compile(r"^[0-9]{12}$")
_PRINCIPAL_ARN = re.compile(r"^arn:[^:]+:(?:iam|sts)::[0-9]{12}:.+$")


@dataclass(frozen=True, slots=True)
class AuthorizationContext:
    """Authenticated execution identity and change correlation."""

    principal_ref: str
    principal_arn: str
    account_id: str
    environment: str
    change_ref: str
    authentication_request_id: str
    trace_id: str
    workload_ref: str
    reason: str | None = None

    def __post_init__(self) -> None:
        for label, value in (
            ("principal_ref", self.principal_ref),
            ("principal_arn", self.principal_arn),
            ("account_id", self.account_id),
            ("environment", self.environment),
            ("change_ref", self.change_ref),
            ("authentication_request_id", self.authentication_request_id),
            ("trace_id", self.trace_id),
            ("workload_ref", self.workload_ref),
        ):
            if not value.strip():
                raise ValueError(f"{label} must not be empty")
        if not _ACCOUNT_ID.fullmatch(self.account_id):
            raise ValueError("account_id must be a 12-digit AWS account id")
        if not _PRINCIPAL_ARN.fullmatch(self.principal_arn):
            raise ValueError("principal_arn must be an authenticated IAM or STS ARN")


@dataclass(frozen=True, slots=True)
class ChangeApprovalEvidence:
    """External approval bound to one immutable destructive scope."""

    approval_id: str
    change_ref: str
    approved_by_principal_arn: str
    executor_principal_arn: str
    plan_digest: str
    account_id: str
    environment: str
    application_id: str
    resource_ids: tuple[str, ...]
    approved_at: datetime
    expires_at: datetime
    cloudtrail_request_id: str
    approver_authentication_request_id: str

    def __post_init__(self) -> None:
        if self.approved_at.tzinfo is None or self.expires_at.tzinfo is None:
            raise ValueError("approval timestamps must be timezone-aware")
        if self.expires_at <= self.approved_at:
            raise ValueError("approval expiry must follow approval time")
        if self.approved_at > datetime.now(UTC):
            raise ValueError("approval evidence must not be future-dated")
        if self.expires_at <= datetime.now(UTC):
            raise ValueError("approval evidence is expired")
        if len(self.resource_ids) != len(set(self.resource_ids)):
            raise ValueError("approval resource ids must be unique")
        if not self.resource_ids:
            raise ValueError("approval must bind at least one resource")
        for label, value in (
            ("approval_id", self.approval_id),
            ("change_ref", self.change_ref),
            ("approved_by_principal_arn", self.approved_by_principal_arn),
            ("executor_principal_arn", self.executor_principal_arn),
            ("plan_digest", self.plan_digest),
            ("account_id", self.account_id),
            ("environment", self.environment),
            ("application_id", self.application_id),
            ("cloudtrail_request_id", self.cloudtrail_request_id),
            (
                "approver_authentication_request_id",
                self.approver_authentication_request_id,
            ),
        ):
            if not value.strip():
                raise ValueError(f"{label} must not be empty")
        if not _ACCOUNT_ID.fullmatch(self.account_id):
            raise ValueError("approval account_id must be a 12-digit AWS account id")
        for label, arn in (
            ("approved_by_principal_arn", self.approved_by_principal_arn),
            ("executor_principal_arn", self.executor_principal_arn),
        ):
            if not _PRINCIPAL_ARN.fullmatch(arn):
                raise ValueError(f"{label} must be an authenticated IAM or STS ARN")
            if arn.split(":", 5)[4] != self.account_id:
                raise ValueError(f"{label} account must match approval account_id")


@dataclass(frozen=True, slots=True)
class LifecycleBarrierEvidence:
    """Owner-confirmed serving-traffic or durable-session barrier."""

    complete: bool
    observation_ref: str
    provider_request_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.observation_ref.strip():
            raise ValueError("barrier observation_ref must not be empty")


@runtime_checkable
class LifecycleAuthorizer(Protocol):
    """Identity/policy decision port."""

    def authorize(
        self,
        action: LifecycleAction,
        resource: ResourceRef,
        context: AuthorizationContext,
    ) -> bool: ...


@runtime_checkable
class EvidencePort(Protocol):
    """Observability/audit evidence port."""

    def emit(self, evidence: LifecycleEvidence) -> None: ...


@runtime_checkable
class HealthDrainPort(Protocol):
    """Health capability drain/readiness port."""

    def drain(self, resource: ResourceRef, context: AuthorizationContext) -> None: ...

    def ready(self, resource: ResourceRef, context: AuthorizationContext) -> None: ...


@runtime_checkable
class TrafficDrainPort(Protocol):
    """Routing, durable-session, and in-flight request drain barrier."""

    def withdraw_routing(
        self, resource: ResourceRef, context: AuthorizationContext
    ) -> LifecycleBarrierEvidence: ...

    def drain_sessions(
        self, resource: ResourceRef, context: AuthorizationContext
    ) -> LifecycleBarrierEvidence: ...

    def await_zero_in_flight(
        self, resource: ResourceRef, context: AuthorizationContext
    ) -> LifecycleBarrierEvidence: ...


@runtime_checkable
class ApprovalPort(Protocol):
    """CD immutable-plan approval port."""

    def verify(
        self,
        plan: DeploymentPlan | TeardownPlan,
        plan_digest: str,
        context: AuthorizationContext,
    ) -> ChangeApprovalEvidence: ...


@runtime_checkable
class ConfigReferencePort(Protocol):
    """Config capability reference-resolution port."""

    def resolve(self, reference: str) -> str: ...


@runtime_checkable
class IamLifecyclePort(Protocol):
    """IAM capability lifecycle port for application-selected roles."""

    def delete_role(
        self,
        role_name: str,
        region: str,
        context: AuthorizationContext,
    ) -> tuple[str, ...]: ...


@runtime_checkable
class OwnerLifecyclePort(Protocol):
    """Owner capability inventory and cleanup contract."""

    @property
    def owner(self) -> str: ...

    def inventory(
        self,
        *,
        region: str,
        account_id: str,
        environment: str,
    ) -> ResourceInventory: ...

    def clean(self, resource: ResourceRef, context: CleanupContext) -> CleanupResult: ...


class AllowAllAuthorizer:
    """Explicit local/test authorizer; production profiles reject this adapter."""

    def authorize(
        self,
        action: LifecycleAction,
        resource: ResourceRef,
        context: AuthorizationContext,
    ) -> bool:
        del action, resource, context
        return True


class NullEvidenceSink:
    """No-op local/test evidence sink."""

    def emit(self, evidence: LifecycleEvidence) -> None:
        del evidence


class NullHealthDrain:
    """No-op drain used only when a profile does not require health integration."""

    def drain(self, resource: ResourceRef, context: AuthorizationContext) -> None:
        del resource, context

    def ready(self, resource: ResourceRef, context: AuthorizationContext) -> None:
        del resource, context


class NullTrafficDrain:
    """No-op traffic drain used only by local profiles."""

    def withdraw_routing(self, resource, context) -> LifecycleBarrierEvidence:
        del resource, context
        return LifecycleBarrierEvidence(True, "local:null-routing")

    def drain_sessions(self, resource, context) -> LifecycleBarrierEvidence:
        del resource, context
        return LifecycleBarrierEvidence(True, "local:null-sessions")

    def await_zero_in_flight(self, resource, context) -> LifecycleBarrierEvidence:
        del resource, context
        return LifecycleBarrierEvidence(True, "local:null-in-flight")


def is_null_port(port: Any) -> bool:
    """Return whether a built-in non-production adapter was supplied."""
    return isinstance(
        port,
        (AllowAllAuthorizer, NullEvidenceSink, NullHealthDrain, NullTrafficDrain),
    )
