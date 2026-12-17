"""Deterministic command adapters; never imported by the runtime package."""

from __future__ import annotations


def contracts() -> tuple[str, ...]:
    """Return the provider-free public-contract certification command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_runtime/test_models_context.py",
        "tests/unit/agentic_runtime/test_identity_evidence.py",
        "tests/unit/agentic_runtime/test_journey_hooks.py",
    )


def architecture() -> tuple[str, ...]:
    """Return the ownership and safe-specification certification command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_runtime/test_ownership.py",
        "tests/unit/agentic_runtime/test_specs.py",
    )


def local() -> tuple[str, ...]:
    """Return the local host, invocation, and provider-adapter command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_runtime/test_host.py",
        "tests/unit/agentic_runtime/test_invoker.py",
        "tests/unit/agentic_runtime/test_provider_hosts.py",
        "tests/unit/agentic_runtime/test_testing.py",
    )
