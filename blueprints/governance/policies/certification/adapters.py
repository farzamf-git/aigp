"""Deterministic command adapters; never imported by policies runtime code."""

from __future__ import annotations

_COMMAND = (
    "uv",
    "run",
    "--extra",
    "dev",
    "--no-sync",
    "pytest",
    "-q",
    "tests/unit/agentic_policies/test_policies.py",
)


def local() -> tuple[str, ...]:
    """Return the capability-scoped local policies command."""

    return _COMMAND


def architecture() -> tuple[str, ...]:
    """Return the policies architecture command."""

    return _COMMAND


def contracts() -> tuple[str, ...]:
    """Return the policies contract command."""

    return _COMMAND


def integration_contracts() -> tuple[str, ...]:
    """Return the contracts integration command."""

    return _COMMAND


def integration_identity() -> tuple[str, ...]:
    """Return the identity integration command."""

    return _COMMAND


def integration_observability() -> tuple[str, ...]:
    """Return the observability integration command."""

    return _COMMAND
