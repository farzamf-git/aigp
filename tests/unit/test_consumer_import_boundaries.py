from pathlib import Path

import pytest

from agentic_harness_testing import (
    ConsumerImportBoundaryError,
    load_public_api_snapshot,
    public_sdk_module_allowlist,
    validate_consumer_sdk_imports,
)


def test_packaged_public_api_snapshot_exposes_module_allowlist() -> None:
    snapshot = load_public_api_snapshot()
    modules = public_sdk_module_allowlist(snapshot)
    assert "agentic_harness" in modules
    assert "agentic_harness_testing" in modules
    assert "agentic_harness_delivery.cd" in modules
    assert modules == tuple(sorted(set(modules)))


def test_consumer_import_gate_rejects_module_absent_from_reviewed_baseline(
    tmp_path: Path,
) -> None:
    source = tmp_path / "consumer.py"
    source.write_text(
        "from agentic_harness.shared.identity.nonexistent import Example\n",
        encoding="utf-8",
    )
    with pytest.raises(
        ConsumerImportBoundaryError,
        match="absent from the reviewed public API baseline",
    ):
        validate_consumer_sdk_imports((tmp_path,))


def test_consumer_import_gate_accepts_public_reexport_facade(tmp_path: Path) -> None:
    source = tmp_path / "consumer.py"
    source.write_text(
        "from agentic_harness_delivery.cd import PromotionRequest\n",
        encoding="utf-8",
    )
    assert validate_consumer_sdk_imports((tmp_path,)) == ()
