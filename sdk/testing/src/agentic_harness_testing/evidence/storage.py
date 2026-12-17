"""Local, content-addressed storage for sanitized evidence only."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from pathlib import Path

from agentic_harness_testing.contracts import EvidenceReference, ProbeResult
from agentic_harness_testing.evidence.sanitization import (
    SanitizationPolicy,
    SanitizedEvidence,
    sanitize_stream,
    sanitize_text,
)


@dataclass(frozen=True, slots=True)
class StoredEvidence:
    """Verified evidence envelope read from local content-addressed storage."""

    reference: EvidenceReference
    content: SanitizedEvidence


class LocalEvidenceStore:
    """Persist sanitized evidence atomically beneath a caller-owned directory."""

    _SCHEMA_VERSION = "1"

    def __init__(
        self,
        root: Path,
        *,
        policy: SanitizationPolicy | None = None,
    ) -> None:
        self._root = root
        self._policy = policy or SanitizationPolicy()

    def store(
        self,
        *,
        kind: str,
        chunks: Iterable[str | bytes],
        evidence_id: str | None = None,
    ) -> EvidenceReference:
        """Sanitize a stream and atomically store its bounded envelope."""

        if not kind or any(
            character not in "abcdefghijklmnopqrstuvwxyz0123456789_.-" for character in kind
        ):
            raise ValueError("kind must contain only lowercase safe-name characters")
        sanitized = sanitize_stream(chunks, policy=self._policy)
        identifier = evidence_id or f"{kind}-{sanitized.digest[:24]}"
        reference = EvidenceReference(
            evidence_id=identifier,
            kind=kind,
            digest=sanitized.digest,
            location=str(self._path(kind, sanitized.digest)),
        )
        envelope = {
            "schema_version": self._SCHEMA_VERSION,
            "reference": reference.model_dump(mode="json"),
            "content": asdict(sanitized),
        }
        destination = self._path(kind, sanitized.digest)
        destination.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(
            destination,
            json.dumps(envelope, sort_keys=True, separators=(",", ":")),
        )
        return reference

    def read(self, reference: EvidenceReference) -> StoredEvidence:
        """Read and verify a stored envelope; digest mismatch fails closed."""

        expected = self._path(reference.kind, reference.digest)
        if reference.location is not None and Path(reference.location) != expected:
            raise ValueError("evidence reference location does not match the configured store")
        payload = json.loads(expected.read_text(encoding="utf-8"))
        stored_reference = EvidenceReference.model_validate(payload["reference"])
        content = SanitizedEvidence(**payload["content"])
        if stored_reference != reference:
            raise ValueError("stored evidence reference does not match the requested reference")
        if content.digest != reference.digest:
            raise ValueError("stored evidence metadata digest does not match its reference")
        actual_digest = hashlib.sha256(content.text.encode("utf-8")).hexdigest()
        if actual_digest != reference.digest:
            raise ValueError("stored evidence content failed digest verification")
        return StoredEvidence(reference=stored_reference, content=content)

    def _path(self, kind: str, digest: str) -> Path:
        return self._root / kind / f"{digest}.json"


class LocalProbeResultStore:
    """Persist immutable sanitized results with an atomic per-probe pointer."""

    _SCHEMA_VERSION = "1"

    def __init__(
        self,
        root: Path,
        *,
        policy: SanitizationPolicy | None = None,
    ) -> None:
        self._root = root.resolve()
        self._policy = policy or SanitizationPolicy()

    def write(self, result: ProbeResult) -> EvidenceReference:
        """Write a privacy-safe result and return its content-addressed reference."""

        sanitized = _sanitize_result(result, policy=self._policy)
        payload = json.dumps(
            sanitized.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
        )
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        probe_key = hashlib.sha256(result.probe_id.encode("utf-8")).hexdigest()
        destination = self._root / "results" / probe_key / f"{digest}.json"
        reference = EvidenceReference(
            evidence_id=f"result-{probe_key[:16]}-{digest[:16]}",
            kind="probe-result",
            digest=digest,
            location=str(destination),
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(
            destination,
            json.dumps(
                {
                    "schema_version": self._SCHEMA_VERSION,
                    "reference": reference.model_dump(mode="json"),
                    "result": sanitized.model_dump(mode="json"),
                },
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
        index = self._root / "index" / f"{probe_key}.json"
        index.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(
            index,
            json.dumps(
                {
                    "schema_version": self._SCHEMA_VERSION,
                    "probe_id": result.probe_id,
                    "reference": reference.model_dump(mode="json"),
                },
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
        return reference

    def read(self, probe_id: str) -> ProbeResult | None:
        """Read and verify the most recently indexed immutable result."""

        probe_key = hashlib.sha256(probe_id.encode("utf-8")).hexdigest()
        index = self._root / "index" / f"{probe_key}.json"
        if not index.is_file():
            return None
        pointer = json.loads(index.read_text(encoding="utf-8"))
        if pointer.get("schema_version") != self._SCHEMA_VERSION:
            raise ValueError("unsupported probe-result index schema")
        if pointer.get("probe_id") != probe_id:
            raise ValueError("probe-result index does not match the requested probe")
        reference = EvidenceReference.model_validate(pointer["reference"])
        if reference.location is None:
            raise ValueError("probe-result reference has no local location")
        path = Path(reference.location)
        expected_parent = (self._root / "results" / probe_key).resolve()
        if path.resolve().parent != expected_parent:
            raise ValueError("probe-result reference escaped the configured store")
        envelope = json.loads(path.read_text(encoding="utf-8"))
        stored_reference = EvidenceReference.model_validate(envelope["reference"])
        if stored_reference != reference:
            raise ValueError("stored probe-result reference does not match its index")
        result_payload = json.dumps(
            envelope["result"],
            sort_keys=True,
            separators=(",", ":"),
        )
        if hashlib.sha256(result_payload.encode("utf-8")).hexdigest() != reference.digest:
            raise ValueError("stored probe result failed digest verification")
        result = ProbeResult.model_validate(envelope["result"])
        if result.probe_id != probe_id:
            raise ValueError("stored probe result belongs to a different probe")
        return result


def _sanitize_result(
    result: ProbeResult,
    *,
    policy: SanitizationPolicy,
) -> ProbeResult:
    failure = result.failure
    if failure is not None:
        failure = failure.model_copy(
            update={"summary": sanitize_text(failure.summary, policy=policy).text}
        )
    return result.model_copy(
        update={
            "summary": sanitize_text(result.summary, policy=policy).text,
            "failure": failure,
            "evidence": tuple(
                reference.model_copy(update={"location": None}) for reference in result.evidence
            ),
        }
    )


def _atomic_write(destination: Path, content: str) -> None:
    descriptor, temporary_name = tempfile.mkstemp(
        dir=destination.parent,
        prefix=f".{destination.name}.",
        suffix=".tmp",
        text=True,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(destination)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
