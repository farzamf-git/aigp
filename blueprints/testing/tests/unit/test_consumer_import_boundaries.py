from pathlib import Path

import pytest

from agentic_harness_testing import (
    ConsumerImportBoundaryError,
    validate_consumer_sdk_imports,
)


def _source(tmp_path: Path, text: str) -> Path:
    root = tmp_path / "src"
    root.mkdir()
    (root / "consumer.py").write_text(text, encoding="utf-8")
    return root


def test_consumer_import_boundary_accepts_explicit_sdk_exports(tmp_path: Path) -> None:
    source = _source(
        tmp_path,
        "from agentic_harness_testing import validate_application_adoption\n",
    )

    assert validate_consumer_sdk_imports((source,), repository_root=tmp_path) == ()


def test_consumer_import_boundary_rejects_ownership_module_without_contract(
    tmp_path: Path,
) -> None:
    source = _source(
        tmp_path,
        "from agentic_harness_testing.adoption.validation import "
        "validate_application_adoption\n",
    )

    with pytest.raises(
        ConsumerImportBoundaryError,
        match="module is absent from the reviewed public API baseline",
    ):
        validate_consumer_sdk_imports((source,), repository_root=tmp_path)


def test_consumer_import_boundary_rejects_private_symbol(tmp_path: Path) -> None:
    source = _source(
        tmp_path,
        "from agentic_harness_testing import _contract_exports\n",
    )

    with pytest.raises(ConsumerImportBoundaryError, match="private symbol"):
        validate_consumer_sdk_imports((source,), repository_root=tmp_path)


def test_consumer_import_boundary_requires_existing_source_root(tmp_path: Path) -> None:
    with pytest.raises(ConsumerImportBoundaryError, match="source root does not exist"):
        validate_consumer_sdk_imports((tmp_path / "missing",), repository_root=tmp_path)
