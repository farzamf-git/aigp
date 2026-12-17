"""Deterministic command adapters; never imported by Routing runtime code."""

from __future__ import annotations


def local() -> tuple[str, ...]:
    """Return the deterministic selection and complexity command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_routing/test_complexity.py",
        "tests/unit/agentic_routing/test_identity_filtering.py",
    )


def architecture() -> tuple[str, ...]:
    """Return the routing-plane and resilience-boundary command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_routing/test_routing.py",
    )


def contracts() -> tuple[str, ...]:
    """Return the authorization and journey-evidence contract command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_routing/test_journey_evidence.py",
    )
