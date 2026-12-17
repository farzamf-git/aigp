"""Repository-wide product-neutrality boundary."""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_FORBIDDEN_PRODUCT_TERM = "mort" + "gage"
_BINARY_SUFFIXES = frozenset(
    {
        ".eot",
        ".gif",
        ".gz",
        ".ico",
        ".jpeg",
        ".jpg",
        ".pdf",
        ".png",
        ".ttf",
        ".whl",
        ".woff",
        ".woff2",
        ".zip",
    }
)


def _repository_files() -> tuple[Path, ...]:
    """Return the repository's tracked file set."""

    result = subprocess.run(
        ("git", "ls-files", "-z"),
        cwd=ROOT,
        capture_output=True,
        check=True,
    )
    return tuple(
        ROOT / raw.decode("utf-8")
        for raw in result.stdout.split(b"\0")
        if raw
    )


def test_repository_contains_no_legacy_product_coupling() -> None:
    """Keep source, docs, configuration, and fixtures application-neutral."""

    violations: list[str] = []
    for path in _repository_files():
        if not path.is_file() or path.suffix.lower() in _BINARY_SUFFIXES:
            continue
        content = path.read_bytes()
        if b"\0" in content:
            continue
        if _FORBIDDEN_PRODUCT_TERM in content.decode(
            "utf-8", errors="strict"
        ).casefold():
            violations.append(path.relative_to(ROOT).as_posix())

    assert not violations, (
        "AIGP must remain independent of the legacy named application; "
        f"remove product-specific references from: {violations}"
    )
