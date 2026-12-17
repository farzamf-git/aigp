"""Least-privilege and IAM policy-correctness validation."""

from agentic_harness_delivery.iam.validation.policies import (
    PRIVILEGE_ESCALATION_ACTIONS,
    validate_catalog,
    validate_role,
)

__all__ = ["PRIVILEGE_ESCALATION_ACTIONS", "validate_catalog", "validate_role"]
