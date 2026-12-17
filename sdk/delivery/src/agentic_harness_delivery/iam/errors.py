"""Actionable IAM capability errors."""

from __future__ import annotations


class IamHarnessError(RuntimeError):
    """Base error for reusable IAM operations."""


class IamValidationError(IamHarnessError):
    """Raised when a plan violates an enforced IAM profile."""


class IamProviderError(IamHarnessError):
    """Raised when an AWS provider operation fails with remediation context."""

    def __init__(
        self,
        message: str,
        *,
        operation: str,
        resource_ref: str,
        remediation: str,
        error_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.operation = operation
        self.resource_ref = resource_ref
        self.remediation = remediation
        self.error_code = error_code
