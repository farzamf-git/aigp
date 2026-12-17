"""Deterministic command adapters; never imported by IAM runtime code."""

from __future__ import annotations

_COMMAND = (
    "uv",
    "run",
    "--extra",
    "dev",
    "--no-sync",
    "pytest",
    "-q",
    "tests/unit/agentic_iam/test_agentcore_harness.py",
    "tests/unit/agentic_iam/test_contracts_planning.py",
    "tests/unit/agentic_iam/test_hardening.py",
    "tests/unit/agentic_iam/test_lifecycle.py",
    "tests/unit/agentic_iam/test_packaged_manifest.py",
    "tests/unit/agentic_iam/test_provider.py",
)


def contracts() -> tuple[str, ...]:
    """Return the IAM contract command."""

    return _COMMAND


def architecture() -> tuple[str, ...]:
    """Return the IAM architecture command."""

    return _COMMAND


def local() -> tuple[str, ...]:
    """Return the capability-scoped local IAM command."""

    return _COMMAND


def least_privilege() -> tuple[str, ...]:
    """Return the least-privilege validation command."""

    return _COMMAND


def integration_deployment() -> tuple[str, ...]:
    """Return the deployment integration command."""

    return _COMMAND


def integration_identity() -> tuple[str, ...]:
    """Return the identity integration command."""

    return _COMMAND


def integration_policies() -> tuple[str, ...]:
    """Return the policies integration command."""

    return _COMMAND


def integration_observability() -> tuple[str, ...]:
    """Return the observability integration command."""

    return _COMMAND
