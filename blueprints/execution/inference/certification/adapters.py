"""Deterministic command adapters; never imported by the inference package."""

from __future__ import annotations


def contracts() -> tuple[str, ...]:
    """Return the normalized contracts and evidence command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_inference/test_journey_evidence.py",
        "tests/unit/agentic_inference/test_default_observability.py",
    )


def architecture() -> tuple[str, ...]:
    """Return the exact-target and API-boundary command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_inference/test_exact_target_invocation.py",
    )


def local() -> tuple[str, ...]:
    """Return the deterministic provider-normalization command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_inference/test_model_compatibility.py",
    )
