"""The public API baseline must match the code in every profile.

tests/packaging/ is skipped in the demo profile, but the release candidate refuses a stale baseline, so this cheap
check runs everywhere (it builds no packages).
"""

from pathlib import Path

from agentic_harness_testing.publication.compatibility import check_public_api_snapshot

ROOT = Path(__file__).resolve().parents[2]


def test_public_api_baseline_is_fresh():
    compatibility = check_public_api_snapshot(ROOT)
    assert compatibility.fresh and compatibility.compatible
