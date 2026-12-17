"""Canonical non-secret infrastructure-reference manifests.

Deployment-discovered names, URLs, ids, and ARNs are runtime configuration, but
they should not be copied into application YAML or accumulated indefinitely in
an opaque environment file. This module owns a strict, content-bound YAML
manifest that applications can generate from live deployment outputs and apply
as an environment overlay.

Each writer owns one named source. Rewriting that source replaces its complete
projection, and any keys it now owns are removed from older sources. This makes
removed or superseded references disappear instead of surviving as stale merge
residue.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import os
import re
import tempfile
import zlib
from collections.abc import Mapping, MutableMapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field, field_validator, model_validator

from agentic_harness.shared.contracts import ImmutableSchema

INFRASTRUCTURE_REFERENCES_FILENAME = "infrastructure-references.yaml"
LEGACY_RUNTIME_ENVIRONMENT_FILENAME = "runtime-environment.json"
INFRASTRUCTURE_REFERENCES_SCHEMA_VERSION = "1"
RUNTIME_REFERENCE_BUNDLE_ENV = "AGENTIC_INFRASTRUCTURE_REFERENCES_BUNDLE"
RUNTIME_REFERENCE_BUNDLE_MAX_CHARS = 5_000
_RUNTIME_REFERENCE_BUNDLE_MAX_BYTES = 64 * 1024

_REFERENCE_KEY = re.compile(r"^[A-Z][A-Z0-9_]{1,127}$")
_SOURCE_ID = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
_ARN_ACCOUNT = re.compile(r"^arn:[^:]+:[^:]*:[^:]*:([0-9]{12}):")
_FORBIDDEN_REFERENCE_KEYS = {
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "API_KEY",
    "AUTHORIZATION",
    "CLIENT_KEY",
    "PASSWORD",
    "SECRET_ACCESS_KEY",
    "SECRET_VALUE",
    "SESSION_TOKEN",
}


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _reference_digest(references: Mapping[str, str]) -> str:
    encoded = json.dumps(
        dict(sorted(references.items())),
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _validate_references(value: Mapping[str, str]) -> dict[str, str]:
    references: dict[str, str] = {}
    for raw_key, raw_value in value.items():
        key = str(raw_key)
        reference = str(raw_value).strip()
        if not _REFERENCE_KEY.fullmatch(key):
            raise ValueError(f"invalid infrastructure reference key: {key!r}")
        if key in _FORBIDDEN_REFERENCE_KEYS or key.endswith(("_PASSWORD", "_SECRET_VALUE")):
            raise ValueError(f"sensitive value cannot be persisted as {key}")
        if not reference:
            raise ValueError(f"infrastructure reference {key} cannot be empty")
        if len(reference) > 16_384:
            raise ValueError(f"infrastructure reference {key} is too large")
        references[key] = reference
    return references


def _account_id(references: Mapping[str, str]) -> str | None:
    account_ids = {
        match.group(1)
        for value in references.values()
        if (match := _ARN_ACCOUNT.match(value)) is not None
    }
    if len(account_ids) > 1:
        raise ValueError("infrastructure references span multiple AWS accounts")
    return next(iter(account_ids), None)


class InfrastructureReferenceMetadata(ImmutableSchema):
    """Provenance for one generated reference projection."""

    generated_at: datetime
    run_id: str = Field(min_length=1, max_length=256)
    profile: str = Field(min_length=1, max_length=128)
    region: str = Field(min_length=1, max_length=64)
    account_id: str | None = Field(default=None, pattern=r"^[0-9]{12}$")
    git_sha: str = Field(default="unknown", min_length=1, max_length=64)
    source_fingerprint: str = Field(default="unknown", min_length=1, max_length=128)
    reference_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class InfrastructureReferenceManifest(ImmutableSchema):
    """Strict, content-bound projection of deployed non-secret references."""

    schema_version: Literal["1"] = INFRASTRUCTURE_REFERENCES_SCHEMA_VERSION
    metadata: InfrastructureReferenceMetadata
    sources: dict[str, dict[str, str]]
    references: dict[str, str]

    @field_validator("sources")
    @classmethod
    def validate_sources(
        cls,
        value: dict[str, dict[str, str]],
    ) -> dict[str, dict[str, str]]:
        validated: dict[str, dict[str, str]] = {}
        for source, references in value.items():
            if not _SOURCE_ID.fullmatch(source):
                raise ValueError(f"invalid infrastructure reference source: {source!r}")
            validated[source] = _validate_references(references)
        return validated

    @field_validator("references")
    @classmethod
    def validate_flat_references(cls, value: dict[str, str]) -> dict[str, str]:
        return _validate_references(value)

    @model_validator(mode="after")
    def validate_projection(self) -> InfrastructureReferenceManifest:
        flattened: dict[str, str] = {}
        for source in sorted(self.sources):
            for key, value in self.sources[source].items():
                if key in flattened:
                    raise ValueError(f"infrastructure reference {key} has multiple owners")
                flattened[key] = value
        if flattened != self.references:
            raise ValueError("flattened infrastructure references do not match source projections")
        if self.metadata.reference_digest != _reference_digest(self.references):
            raise ValueError("infrastructure reference digest does not match")
        if self.metadata.account_id != _account_id(self.references):
            raise ValueError("infrastructure reference account metadata does not match")
        return self


def infrastructure_references_path(directory: str | Path) -> Path:
    """Return the canonical manifest path under ``directory``."""

    return Path(directory) / INFRASTRUCTURE_REFERENCES_FILENAME


def load_infrastructure_references(
    path: str | Path,
    *,
    expected_run_id: str | None = None,
    expected_region: str | None = None,
) -> InfrastructureReferenceManifest:
    """Load and validate a canonical infrastructure-reference manifest."""

    manifest_path = Path(path)
    raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise ValueError("infrastructure reference manifest must be an object")
    manifest = InfrastructureReferenceManifest.model_validate(raw)
    if expected_run_id is not None and manifest.metadata.run_id != expected_run_id:
        raise ValueError("infrastructure reference manifest belongs to another run")
    if expected_region is not None and manifest.metadata.region != expected_region:
        raise ValueError("infrastructure reference manifest belongs to another region")
    return manifest


def load_reference_overlay(
    directory: str | Path,
    *,
    expected_run_id: str | None = None,
    expected_region: str | None = None,
) -> dict[str, str]:
    """Load canonical references, with read-only compatibility for legacy JSON."""

    run_dir = Path(directory)
    manifest_path = infrastructure_references_path(run_dir)
    if manifest_path.is_file():
        return dict(
            load_infrastructure_references(
                manifest_path,
                expected_run_id=expected_run_id,
                expected_region=expected_region,
            ).references
        )
    legacy_path = run_dir / LEGACY_RUNTIME_ENVIRONMENT_FILENAME
    if not legacy_path.is_file():
        return {}
    raw = json.loads(legacy_path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise ValueError("legacy runtime environment must be an object")
    return _validate_references(
        {
            str(key): str(value)
            for key, value in raw.items()
            if isinstance(key, str) and isinstance(value, str)
        }
    )


def apply_reference_overlay(
    directory: str | Path,
    *,
    environ: MutableMapping[str, str] | None = None,
    expected_run_id: str | None = None,
    expected_region: str | None = None,
) -> dict[str, str]:
    """Validate and apply one non-secret reference projection to an environment."""

    references = load_reference_overlay(
        directory,
        expected_run_id=expected_run_id,
        expected_region=expected_region,
    )
    target = os.environ if environ is None else environ
    target.update(references)
    return references


def apply_infrastructure_reference_file(
    path: str | Path,
    *,
    environ: MutableMapping[str, str] | None = None,
    expected_run_id: str | None = None,
    expected_region: str | None = None,
) -> dict[str, str]:
    """Validate and apply one explicit canonical manifest file."""

    manifest = load_infrastructure_references(
        path,
        expected_run_id=expected_run_id,
        expected_region=expected_region,
    )
    references = dict(manifest.references)
    target = os.environ if environ is None else environ
    target.update(references)
    return references


def encode_runtime_reference_bundle(references: Mapping[str, str]) -> str:
    """Encode validated non-secret references into one bounded runtime value.

    AgentCore Runtime currently accepts at most 50 environment variables but
    permits values up to 5,000 characters. A compressed, content-bound bundle
    keeps deployment-discovered references within that control-plane contract
    without putting generated state into source-controlled application YAML.
    """

    validated = _validate_references(references)
    payload = {
        "schema_version": INFRASTRUCTURE_REFERENCES_SCHEMA_VERSION,
        "reference_digest": _reference_digest(validated),
        "references": dict(sorted(validated.items())),
    }
    raw_payload = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    if len(raw_payload) > _RUNTIME_REFERENCE_BUNDLE_MAX_BYTES:
        raise ValueError("runtime infrastructure-reference bundle expands beyond its limit")
    encoded = base64.urlsafe_b64encode(gzip.compress(raw_payload, mtime=0)).decode("ascii")
    if len(encoded) > RUNTIME_REFERENCE_BUNDLE_MAX_CHARS:
        raise ValueError(
            "runtime infrastructure-reference bundle exceeds AgentCore's "
            f"{RUNTIME_REFERENCE_BUNDLE_MAX_CHARS}-character value limit"
        )
    return encoded


def decode_runtime_reference_bundle(value: str) -> dict[str, str]:
    """Decode and validate one content-bound runtime reference bundle."""

    encoded = str(value).strip()
    if not encoded:
        raise ValueError("runtime infrastructure-reference bundle cannot be empty")
    if len(encoded) > RUNTIME_REFERENCE_BUNDLE_MAX_CHARS:
        raise ValueError("runtime infrastructure-reference bundle is too large")
    try:
        compressed = base64.b64decode(encoded, altchars=b"-_", validate=True)
        decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
        decoded = decompressor.decompress(
            compressed,
            _RUNTIME_REFERENCE_BUNDLE_MAX_BYTES + 1,
        )
        if (
            len(decoded) > _RUNTIME_REFERENCE_BUNDLE_MAX_BYTES
            or decompressor.unconsumed_tail
            or not decompressor.eof
        ):
            raise ValueError("runtime infrastructure-reference bundle expands beyond its limit")
        payload = json.loads(decoded)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("runtime infrastructure-reference bundle is malformed") from exc
    if not isinstance(payload, Mapping):
        raise ValueError("runtime infrastructure-reference bundle must contain an object")
    if set(payload) != {"schema_version", "reference_digest", "references"}:
        raise ValueError("runtime infrastructure-reference bundle has unexpected fields")
    if payload["schema_version"] != INFRASTRUCTURE_REFERENCES_SCHEMA_VERSION:
        raise ValueError("unsupported runtime infrastructure-reference bundle version")
    raw_references = payload["references"]
    if not isinstance(raw_references, Mapping):
        raise ValueError("runtime infrastructure-reference bundle references must be an object")
    references = _validate_references(raw_references)
    if payload["reference_digest"] != _reference_digest(references):
        raise ValueError("runtime infrastructure-reference bundle digest does not match")
    return references


def apply_runtime_reference_bundle(
    value: str,
    *,
    environ: MutableMapping[str, str] | None = None,
) -> dict[str, str]:
    """Apply a runtime bundle without silently replacing conflicting inputs."""

    references = decode_runtime_reference_bundle(value)
    target = os.environ if environ is None else environ
    conflicts = sorted(
        key for key, reference in references.items() if key in target and target[key] != reference
    )
    if conflicts:
        raise ValueError(
            "runtime infrastructure-reference bundle conflicts with existing values: "
            + ", ".join(conflicts)
        )
    target.update(references)
    return references


def persist_infrastructure_references(
    path: str | Path,
    *,
    source: str,
    references: Mapping[str, str],
    run_id: str,
    profile: str,
    region: str,
    git_sha: str = "unknown",
    source_fingerprint: str = "unknown",
    legacy_path: str | Path | None = None,
    replace_all: bool = False,
) -> InfrastructureReferenceManifest:
    """Replace one source projection and atomically persist the flattened YAML."""

    if not _SOURCE_ID.fullmatch(source):
        raise ValueError(f"invalid infrastructure reference source: {source!r}")
    manifest_path = Path(path)
    sources: dict[str, dict[str, str]] = {}
    if replace_all:
        sources = {}
    elif manifest_path.is_file():
        existing = load_infrastructure_references(manifest_path)
        sources = {owner: dict(values) for owner, values in existing.sources.items()}
    elif legacy_path is not None and Path(legacy_path).is_file():
        legacy = load_reference_overlay(Path(legacy_path).parent)
        if legacy:
            sources["legacy-import"] = legacy

    owned = _validate_references(references)
    for values in sources.values():
        for key in owned:
            values.pop(key, None)
    sources = {owner: values for owner, values in sources.items() if values}
    if owned:
        sources[source] = owned
    else:
        sources.pop(source, None)

    flattened: dict[str, str] = {}
    for owner in sorted(sources):
        for key, value in sorted(sources[owner].items()):
            if key in flattened:
                raise ValueError(f"infrastructure reference {key} has multiple owners")
            flattened[key] = value
    manifest = InfrastructureReferenceManifest(
        metadata=InfrastructureReferenceMetadata(
            generated_at=_utc_now(),
            run_id=run_id,
            profile=profile,
            region=region,
            account_id=_account_id(flattened),
            git_sha=git_sha or "unknown",
            source_fingerprint=source_fingerprint or "unknown",
            reference_digest=_reference_digest(flattened),
        ),
        sources=sources,
        references=flattened,
    )
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    payload = yaml.safe_dump(
        manifest.model_dump(mode="json"),
        sort_keys=True,
        allow_unicode=False,
    )
    fd, temporary = tempfile.mkstemp(prefix=".infrastructure-references-", dir=manifest_path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(payload)
        os.replace(temporary, manifest_path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return manifest
