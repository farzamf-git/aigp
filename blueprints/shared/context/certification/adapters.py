"""Deterministic Context Compiler certification commands."""


def local() -> tuple[str, ...]:
    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/agentic_context/test_context_compiler.py",
        "tests/unit/agentic_context/test_context_sources.py",
    )


def architecture() -> tuple[str, ...]:
    return (
        "uv",
        "run",
        "--extra",
        "dev",
        "--no-sync",
        "pytest",
        "-q",
        "tests/unit/test_repository_architecture.py",
        "tests/unit/test_documentation_freshness.py",
    )


def contracts() -> tuple[str, ...]:
    return local()
