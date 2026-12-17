"""Deterministic command adapters; never imported by CI runtime code."""

from __future__ import annotations

_COMMAND = (
    "uv",
    "run",
    "--extra",
    "dev",
    "--no-sync",
    "pytest",
    "-q",
    "tests/unit/agentic_ci/test_certification_suite.py",
    "tests/unit/agentic_ci/test_ci.py",
    "tests/unit/agentic_ci/test_delivery_identity_observability_conformance.py",
    "tests/unit/agentic_ci/test_evidence_workspace.py",
    "tests/unit/agentic_ci/test_oci_private_package_secrets.py",
    "tests/unit/agentic_ci/test_ownership_structure.py",
    "tests/unit/agentic_ci/test_release.py",
)


def contracts() -> tuple[str, ...]:
    """Return the CI contract command."""

    return _COMMAND


def architecture() -> tuple[str, ...]:
    """Return the CI architecture command."""

    return _COMMAND


def local() -> tuple[str, ...]:
    """Return the capability-scoped local CI command."""

    return _COMMAND


def supply_chain() -> tuple[str, ...]:
    """Return the CI supply-chain command."""

    return _COMMAND


def integration_evaluation() -> tuple[str, ...]:
    """Return the evaluation integration command."""

    return _COMMAND


def integration_observability() -> tuple[str, ...]:
    """Return the observability integration command."""

    return _COMMAND
