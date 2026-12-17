"""Deterministic command adapters; never imported by Registry runtime code."""

from __future__ import annotations


def local() -> tuple[str, ...]:
    """Return the local catalog and provider-seam command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_registry/test_registry.py",
    )


def architecture() -> tuple[str, ...]:
    """Return the description-only registry boundary command."""

    return local()


def contracts() -> tuple[str, ...]:
    """Return the admission, identity, and prompt-reference contract command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_registry/test_registration.py",
        "tests/unit/agentic_registry/test_identity_requirements.py",
    )
