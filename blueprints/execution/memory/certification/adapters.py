"""Deterministic command adapters; never imported by memory runtime code."""

from __future__ import annotations


def contracts() -> tuple[str, ...]:
    """Return the tenancy, authority, and evidence-contract command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_memory/test_models_and_namespaces.py",
        "tests/unit/agentic_memory/test_identity_authorization.py",
        "tests/unit/agentic_memory/test_journey_evidence.py",
        "tests/unit/agentic_memory/test_tenant_governance.py",
    )


def architecture() -> tuple[str, ...]:
    """Return the backend-boundary and resource-specification command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_memory/test_dynamodb_and_boundaries.py",
        "tests/unit/agentic_memory/test_resources.py",
        "tests/unit/agentic_memory/test_agentcore.py",
    )


def local() -> tuple[str, ...]:
    """Return the local retrieval and revision-lifecycle command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_memory/test_local_and_policy.py",
        "tests/unit/agentic_memory/test_ledger_and_publication.py",
    )
