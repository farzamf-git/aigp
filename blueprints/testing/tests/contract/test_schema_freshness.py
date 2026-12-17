"""Public JSON Schema artifacts must match the immutable models."""

from pathlib import Path

from agentic_harness_testing import schema_manifest, stale_schemas


def test_checked_in_schemas_are_current() -> None:
    schema_root = (
        Path(__file__).parents[4]
        / "sdk"
        / "testing"
        / "src"
        / "agentic_harness_testing"
        / "schemas"
    )

    assert stale_schemas(schema_root) == ()
    assert schema_manifest()["schema_version"] == "1"
