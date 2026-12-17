"""Tests for stable plan and source fingerprints."""

from pathlib import Path

import pytest

from agentic_harness_testing.planning import fingerprint_files, stable_fingerprint


def test_stable_fingerprint_ignores_mapping_and_set_order() -> None:
    first = {"phases": {"local", "container"}, "graph": {"b": ["a"], "a": []}}
    second = {"graph": {"a": [], "b": ["a"]}, "phases": {"container", "local"}}

    assert stable_fingerprint(first) == stable_fingerprint(second)


def test_file_fingerprint_is_content_and_relative_path_sensitive(tmp_path: Path) -> None:
    package = tmp_path / "package"
    package.mkdir()
    source = package / "module.py"
    source.write_text("VALUE = 1\n", encoding="utf-8")

    first = fingerprint_files(tmp_path, ("package/**",))
    source.write_text("VALUE = 2\n", encoding="utf-8")
    second = fingerprint_files(tmp_path, ("package/**",))

    assert first != second
    assert second == fingerprint_files(tmp_path, ("package/**",))


def test_file_fingerprint_rejects_paths_outside_the_root(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unsafe fingerprint pattern"):
        fingerprint_files(tmp_path, ("../outside/**",))
