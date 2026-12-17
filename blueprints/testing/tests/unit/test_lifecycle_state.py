"""Tests for resumable certification state."""

from datetime import UTC, datetime

import pytest

from agentic_harness_testing.contracts import ProbeResult, ProbeStatus
from agentic_harness_testing.lifecycle import FileResumeStore, ResumeSnapshot


def test_file_resume_store_round_trips_atomically(tmp_path) -> None:
    result = ProbeResult(
        probe_id="probe-1",
        status=ProbeStatus.PASS,
        summary="passed",
        started_at=datetime(2026, 9, 23, tzinfo=UTC),
        ended_at=datetime(2026, 9, 23, tzinfo=UTC),
        source_fingerprint="a" * 64,
    )
    store = FileResumeStore(tmp_path)
    snapshot = ResumeSnapshot(
        run_id="run-1",
        plan_digest="a" * 64,
        results=(result,),
    )

    store.save(snapshot)

    assert store.load("run-1") == snapshot
    assert not tuple(tmp_path.glob("*.tmp"))


def test_file_resume_store_rejects_path_traversal(tmp_path) -> None:
    store = FileResumeStore(tmp_path)

    with pytest.raises(ValueError, match="unsafe"):
        store.load("../outside")
