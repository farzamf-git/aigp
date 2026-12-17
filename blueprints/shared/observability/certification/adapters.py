"""Deterministic command adapters; never imported by Observability runtime code."""

from __future__ import annotations


def local() -> tuple[str, ...]:
    """Return the local instrumentation and propagation command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_observability/test_instrumentation.py",
        "tests/unit/agentic_observability/test_journey.py",
        "tests/unit/agentic_observability/test_propagation.py",
    )


def architecture() -> tuple[str, ...]:
    """Return the exporter-neutral ownership and AWS-specification command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_observability/test_module_ownership.py",
        "tests/unit/agentic_observability/test_aws_specs.py",
        "tests/unit/agentic_observability/test_sampling.py",
    )


def contracts() -> tuple[str, ...]:
    """Return the journey, continuation, and identity-evidence contract command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_observability/test_evidence.py",
        "tests/unit/agentic_observability/test_delivery_health.py",
        "tests/unit/agentic_observability/test_continuation.py",
        "tests/unit/agentic_observability/test_identity_evidence.py",
    )
