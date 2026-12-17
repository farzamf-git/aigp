"""Focused tests for streaming privacy-safe evidence handling."""

import hashlib
import json
from pathlib import Path

import pytest

from agentic_harness_testing.contracts import (
    EvidenceReference,
    ProbeResult,
    ProbeStatus,
    utc_now,
)
from agentic_harness_testing.evidence import (
    LocalEvidenceStore,
    LocalProbeResultStore,
    SanitizationPolicy,
    StreamingEvidenceSanitizer,
    sanitize_stream,
)


def test_streaming_sanitizer_redacts_values_split_across_chunks() -> None:
    synthetic_access_key = "AKIA" + "ABCDEFGHIJKLMNOP"
    result = sanitize_stream(
        (
            b"authorization: Bear",
            b"er abc.def.ghi\nemail=jane@example.com\n",
            f"aws={synthetic_access_key} password='hunter2'",
        ),
        policy=SanitizationPolicy(explicit_secrets=("hunter2",)),
    )

    assert "abc.def.ghi" not in result.text
    assert "jane@example.com" not in result.text
    assert synthetic_access_key not in result.text
    assert "hunter2" not in result.text
    assert result.redaction_count >= 4
    assert len(result.digest) == 64


def test_streaming_sanitizer_bounds_input_and_output() -> None:
    result = sanitize_stream(
        ("x" * 400, "secret=should-not-be-retained"),
        policy=SanitizationPolicy(max_input_bytes=300, max_output_characters=100),
    )

    assert result.truncated is True
    assert len(result.text) == 100
    assert result.text.endswith("[TRUNCATED BY AGENTIC TESTING]\n")
    assert "should-not-be-retained" not in result.text


def test_sanitizer_cannot_be_reused_after_finalize() -> None:
    sanitizer = StreamingEvidenceSanitizer()
    sanitizer.feed("safe")
    sanitizer.finish()

    with pytest.raises(RuntimeError, match="finalized"):
        sanitizer.feed("late")
    with pytest.raises(RuntimeError, match="already been finalized"):
        sanitizer.finish()


def test_local_store_persists_only_sanitized_content_and_verifies_digest(tmp_path: Path) -> None:
    store = LocalEvidenceStore(tmp_path)
    reference = store.store(
        kind="command",
        chunks=("Bearer secret-token\n", "user@example.com"),
    )

    serialized = Path(reference.location or "").read_text(encoding="utf-8")
    assert "secret-token" not in serialized
    assert "user@example.com" not in serialized
    stored = store.read(reference)
    assert stored.content.digest == reference.digest
    assert "[REDACTED]" in stored.content.text

    Path(reference.location or "").write_text(
        serialized.replace("Bearer", "Changed"), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="digest verification"):
        store.read(reference)


def test_local_store_rejects_unsafe_kind() -> None:
    with pytest.raises(ValueError, match="safe-name"):
        LocalEvidenceStore(Path(".")).store(kind="../escape", chunks=("safe",))


def test_probe_result_store_implements_sanitized_content_addressed_read_write(
    tmp_path: Path,
) -> None:
    now = utc_now()
    store = LocalProbeResultStore(tmp_path)
    result = ProbeResult(
        probe_id="identity.live",
        status=ProbeStatus.PASS,
        summary="user admin@example.com used token=top-secret",
        started_at=now,
        ended_at=now,
        source_fingerprint="a" * 64,
        evidence=(
            EvidenceReference(
                evidence_id="trace-1",
                kind="trace",
                digest="b" * 64,
                location="/private/evidence.json",
            ),
        ),
    )

    reference = store.write(result)
    stored = store.read(result.probe_id)

    assert stored is not None
    assert "admin@example.com" not in stored.summary
    assert "top-secret" not in stored.summary
    assert stored.evidence[0].location is None
    assert (
        reference.digest
        == hashlib.sha256(
            json.dumps(
                stored.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()
    )


def test_probe_result_store_detects_tampered_content(tmp_path: Path) -> None:
    now = utc_now()
    store = LocalProbeResultStore(tmp_path)
    reference = store.write(
        ProbeResult(
            probe_id="contracts.local",
            status=ProbeStatus.PASS,
            summary="passed",
            started_at=now,
            ended_at=now,
            source_fingerprint="a" * 64,
        )
    )
    path = Path(reference.location or "")
    envelope = json.loads(path.read_text(encoding="utf-8"))
    envelope["result"]["summary"] = "tampered"
    path.write_text(json.dumps(envelope), encoding="utf-8")

    with pytest.raises(ValueError, match="digest verification"):
        store.read("contracts.local")
