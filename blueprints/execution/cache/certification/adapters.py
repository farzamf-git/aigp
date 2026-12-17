"""Deterministic command adapters; never imported by cache runtime code."""

from __future__ import annotations


def contracts() -> tuple[str, ...]:
    """Return the scope, key, authorization, and evidence command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_caching/test_models_and_keys.py",
        "tests/unit/agentic_caching/test_identity_evidence.py",
        "tests/unit/agentic_caching/test_journey_evidence.py",
        "tests/unit/agentic_caching/test_semantic_and_integrations.py",
    )


def architecture() -> tuple[str, ...]:
    """Return the ownership, profile, and backend-boundary command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_caching/test_ownership_async_profiles.py",
        "tests/unit/agentic_caching/test_backends.py",
        "tests/unit/agentic_caching/test_valkey_backend.py",
    )


def local() -> tuple[str, ...]:
    """Return the deterministic exact, semantic, and coalescing command."""

    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_caching/test_service.py",
        "tests/unit/agentic_caching/test_semantic_memory.py",
        "tests/unit/agentic_caching/test_singleflight.py",
        "tests/unit/agentic_caching/test_tools.py",
        "tests/unit/agentic_caching/test_prompt.py",
    )
