"""Deterministic command adapters; never imported by Identity runtime code."""

from __future__ import annotations


def local() -> tuple[str, ...]:
    """Return the local principal, context, and inbound-auth command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_identity/test_models.py",
        "tests/unit/agentic_identity/test_context_service.py",
        "tests/unit/agentic_identity/test_inbound.py",
    )


def architecture() -> tuple[str, ...]:
    """Return the identity ownership and trust-boundary command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_identity/test_module_ownership.py",
        "tests/unit/agentic_identity/test_identity_core_modernization.py",
    )


def contracts() -> tuple[str, ...]:
    """Return the propagation, authority, and safe-evidence contract command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_identity/test_propagation.py",
        "tests/unit/agentic_identity/test_authority_propagation_e2e.py",
        "tests/unit/agentic_identity/test_evidence.py",
        "tests/unit/agentic_identity/test_target_requirements.py",
    )
