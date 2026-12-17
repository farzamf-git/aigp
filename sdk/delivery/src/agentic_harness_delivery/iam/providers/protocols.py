"""Provider boundary for IAM control-plane operations."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from agentic_harness_delivery.iam.contracts import (
    AssumedRoleSession,
    AssumeRoleSessionRequest,
    AwsCustomPolicyCheckResult,
    AwsPolicyType,
    AwsPolicyValidationFinding,
    PolicySimulationEvidence,
    PolicySimulationRequest,
    RoleSnapshot,
    RoleSpec,
)


class IamProvider(Protocol):
    """Control-plane operations required by the reusable lifecycle service."""

    def account_id(self) -> str:
        """Return the current AWS account id."""

    def get_role(self, role_name: str) -> RoleSnapshot | None:
        """Return observed role state or ``None``."""

    def upsert_role(self, spec: RoleSpec, *, source_account: str) -> str:
        """Converge one role and return its ARN."""

    def restore_role(self, snapshot: RoleSnapshot | None, *, role_name: str) -> None:
        """Restore a complete pre-mutation image, or delete a newly created role."""

    def resolve_role_arn(self, role_name: str) -> str:
        """Return an existing role ARN."""

    def delete_role(self, role_name: str) -> None:
        """Detach policies and delete a role if it exists."""

    def ensure_instance_profile(self, role_name: str) -> str:
        """Ensure a same-name instance profile contains the role."""

    def delete_instance_profile(self, profile_name: str) -> None:
        """Remove roles and delete an instance profile if it exists."""

    def attach_managed_policy(self, role_name: str, policy_arn: str) -> None:
        """Attach a managed policy idempotently."""

    def simulate(self, request: PolicySimulationRequest) -> tuple[PolicySimulationEvidence, ...]:
        """Run a paginated IAM principal-policy simulation."""

    def simulate_custom(
        self,
        request: PolicySimulationRequest,
        *,
        policy_documents: tuple[Mapping[str, Any], ...],
    ) -> tuple[PolicySimulationEvidence, ...]:
        """Run pre-mutation simulation against supplied policy documents."""

    def required_context_keys(
        self,
        policy_documents: tuple[Mapping[str, Any], ...],
    ) -> tuple[str, ...]:
        """Discover context keys required by custom policies."""

    def validate_policy(
        self,
        document: Mapping[str, Any],
        *,
        policy_type: AwsPolicyType,
    ) -> tuple[AwsPolicyValidationFinding, ...]:
        """Run IAM Access Analyzer policy validation."""

    def check_no_new_access(
        self,
        document: Mapping[str, Any],
        *,
        existing_document: Mapping[str, Any],
        policy_type: AwsPolicyType,
    ) -> AwsCustomPolicyCheckResult:
        """Run Access Analyzer ``CheckNoNewAccess`` against an approved baseline."""

    def check_access_not_granted(
        self,
        document: Mapping[str, Any],
        *,
        actions: tuple[str, ...],
        policy_type: AwsPolicyType,
    ) -> AwsCustomPolicyCheckResult:
        """Run Access Analyzer ``CheckAccessNotGranted`` for denied actions."""

    def check_no_public_access(
        self,
        document: Mapping[str, Any],
        *,
        resource_type: str,
    ) -> AwsCustomPolicyCheckResult:
        """Run Access Analyzer ``CheckNoPublicAccess``."""

    def assume_role_session(self, request: AssumeRoleSessionRequest) -> AssumedRoleSession:
        """Issue a source-identity and session-tag attributed role session."""
