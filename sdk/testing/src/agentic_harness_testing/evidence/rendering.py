"""Bounded, content-free rendering of probe results."""

from __future__ import annotations

import json
from collections.abc import Iterable
from xml.etree.ElementTree import Element, SubElement, tostring

from agentic_harness_testing.contracts import ProbeResult, ProbeStatus, RunSummary
from agentic_harness_testing.evidence.sanitization import SanitizationPolicy, sanitize_text

_SUMMARY_POLICY = SanitizationPolicy(max_input_bytes=4096, max_output_characters=2048)


def _projection(result: ProbeResult) -> dict[str, object]:
    summary = sanitize_text(result.summary, policy=_SUMMARY_POLICY).text
    failure = None
    if result.failure is not None:
        failure = {
            "class": result.failure.failure_class.value,
            "retryable": result.failure.retryable,
            "owner": result.failure.owner,
            "fingerprint": result.failure.fingerprint,
            "summary": sanitize_text(result.failure.summary, policy=_SUMMARY_POLICY).text,
        }
    return {
        "probe_id": result.probe_id,
        "status": result.status.value,
        "summary": summary,
        "started_at": result.started_at.isoformat(),
        "ended_at": result.ended_at.isoformat(),
        "attempts": result.attempts,
        "source_fingerprint": result.source_fingerprint,
        "usage": result.usage.model_dump(mode="json"),
        "evidence": [
            {
                "evidence_id": item.evidence_id,
                "kind": item.kind,
                "digest": item.digest,
            }
            for item in result.evidence
        ],
        "failure": failure,
    }


def render_probe_result(result: ProbeResult) -> str:
    """Render one deterministic JSON record without embedding evidence content."""

    return json.dumps(_projection(result), sort_keys=True, separators=(",", ":"))


def render_probe_results(results: Iterable[ProbeResult]) -> str:
    """Render a compact Markdown table ordered by probe identifier."""

    rows = ["| Probe | Status | Attempts | Summary |", "| --- | --- | ---: | --- |"]
    for result in sorted(results, key=lambda item: item.probe_id):
        summary = sanitize_text(result.summary, policy=_SUMMARY_POLICY).text
        summary = summary.replace("|", r"\|").replace("\n", " ")
        rows.append(
            f"| `{result.probe_id}` | {result.status.value} | {result.attempts} | {summary} |"
        )
    return "\n".join(rows) + "\n"


def render_junit_report(summary: RunSummary, results: Iterable[ProbeResult]) -> str:
    """Render bounded JUnit evidence for CI without embedding command output."""

    ordered = tuple(sorted(results, key=lambda item: item.probe_id))
    suite = Element(
        "testsuite",
        {
            "name": "agentic-harness-certification",
            "tests": str(len(ordered)),
            "failures": str(summary.failed),
            "skipped": str(summary.skipped),
            "time": f"{(summary.ended_at - summary.started_at).total_seconds():.6f}"
            if summary.ended_at is not None
            else "0",
        },
    )
    for result in ordered:
        case = SubElement(
            suite,
            "testcase",
            {
                "classname": "agentic_harness_testing",
                "name": result.probe_id,
                "time": f"{(result.ended_at - result.started_at).total_seconds():.6f}",
            },
        )
        safe_summary = sanitize_text(result.summary, policy=_SUMMARY_POLICY).text
        if result.status is ProbeStatus.FAIL:
            failure = SubElement(
                case,
                "failure",
                {
                    "type": (
                        result.failure.failure_class.value
                        if result.failure is not None
                        else "application"
                    )
                },
            )
            failure.text = safe_summary
        elif result.status in {
            ProbeStatus.SKIP,
            ProbeStatus.NOT_RUN,
            ProbeStatus.NOT_APPLICABLE,
        }:
            skipped = SubElement(case, "skipped")
            skipped.text = safe_summary
        else:
            output = SubElement(case, "system-out")
            output.text = safe_summary
    return tostring(suite, encoding="unicode", xml_declaration=True)
