"""Focused tests for bounded content-free result rendering."""

import json
from datetime import UTC, datetime

from agentic_harness_testing.contracts import (
    EvidenceReference,
    FailureClass,
    FailureClassification,
    ProbeResult,
    ProbeStatus,
)
from agentic_harness_testing.evidence import render_probe_result, render_probe_results


def _result(probe_id: str, status: ProbeStatus = ProbeStatus.PASS) -> ProbeResult:
    now = datetime.now(UTC)
    failure = None
    if status is ProbeStatus.FAIL:
        failure = FailureClassification(
            failure_class=FailureClass.AUTHORIZATION,
            owner="identity",
            fingerprint="f" * 64,
            summary="token=top-secret",
        )
    return ProbeResult(
        probe_id=probe_id,
        status=status,
        summary="contact admin@example.com",
        started_at=now,
        ended_at=now,
        source_fingerprint="source",
        evidence=(
            EvidenceReference(
                evidence_id="evidence-1",
                kind="command",
                digest="e" * 64,
                location="/private/path/evidence.json",
            ),
        ),
        failure=failure,
    )


def test_json_renderer_omits_evidence_location_and_sanitizes_summaries() -> None:
    rendered = render_probe_result(_result("probe", ProbeStatus.FAIL))
    payload = json.loads(rendered)

    assert "admin@example.com" not in rendered
    assert "top-secret" not in rendered
    assert "/private/path" not in rendered
    assert payload["evidence"] == [
        {"digest": "e" * 64, "evidence_id": "evidence-1", "kind": "command"}
    ]


def test_markdown_renderer_is_stable_and_escapes_cells() -> None:
    first = _result("z-probe")
    second = _result("a-probe").model_copy(update={"summary": "safe | summary"})

    rendered = render_probe_results((first, second))

    assert rendered.index("a-probe") < rendered.index("z-probe")
    assert r"safe \| summary" in rendered
