"""Deterministic command adapters; never imported by CD runtime code."""

from __future__ import annotations

_COMMAND = (
    "uv",
    "run",
    "--extra",
    "dev",
    "--no-sync",
    "pytest",
    "-q",
    "tests/unit/agentic_cd/test_coordinator.py",
    "tests/unit/agentic_cd/test_delivery_identity_observability_evidence.py",
    "tests/unit/agentic_cd/test_models_and_state.py",
    "tests/unit/agentic_cd/test_ownership_and_compatibility.py",
)


def contracts() -> tuple[str, ...]:
    """Return the CD contract command."""

    return _COMMAND


def architecture() -> tuple[str, ...]:
    """Return the CD architecture command."""

    return _COMMAND


def local() -> tuple[str, ...]:
    """Return the capability-scoped local CD command."""

    return _COMMAND


def artifact_binding() -> tuple[str, ...]:
    """Return the exact artifact-binding command."""

    return _COMMAND


def integration_ci() -> tuple[str, ...]:
    """Return the CI integration command."""

    return _COMMAND


def integration_deployment() -> tuple[str, ...]:
    """Return the deployment integration command."""

    return _COMMAND


def integration_evaluation() -> tuple[str, ...]:
    """Return the evaluation integration command."""

    return _COMMAND


def integration_health() -> tuple[str, ...]:
    """Return the health integration command."""

    return _COMMAND


def integration_identity() -> tuple[str, ...]:
    """Return the identity integration command."""

    return _COMMAND


def integration_observability() -> tuple[str, ...]:
    """Return the observability integration command."""

    return _COMMAND


def integration_policies() -> tuple[str, ...]:
    """Return the policies integration command."""

    return _COMMAND
