"""Compatibility functions for the pre-refactor procedural IAM API."""

from agentic_harness_delivery.iam.compatibility.lifecycle import (
    SSM_MANAGED_POLICY_ARN,
    WILDCARD,
    attach_managed_policy,
    attach_ssm_core,
    create_all,
    create_role,
    delete_instance_profile,
    delete_role,
    ensure_instance_profile,
    print_roles,
    resolve_role_arn,
)

__all__ = [
    "SSM_MANAGED_POLICY_ARN",
    "WILDCARD",
    "attach_managed_policy",
    "attach_ssm_core",
    "create_all",
    "create_role",
    "delete_instance_profile",
    "delete_role",
    "ensure_instance_profile",
    "print_roles",
    "resolve_role_arn",
]
