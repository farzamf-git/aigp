"""Provider-neutral conformance gates over host-supplied data."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import (
    EVIDENCE_SCHEMA_VERSION,
    EvidenceEnvelope,
    ImmutableSchema,
    SchemaVersion,
    require_compatible_version,
)
from agentic_harness_delivery.ci.contracts.evidence import (
    CheckEvidence,
    CheckStatus,
    EvidenceAttribute,
)

_IMPORT_ROOT = r"^[a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)*$"
_SAFE_NAME = r"^[a-zA-Z0-9][a-zA-Z0-9_.:/@+-]{0,255}$"
_DEFAULT_DENIED_NAMES = frozenset(
    {
        "authorization",
        "cookie",
        "credential",
        "document",
        "email",
        "payload",
        "password",
        "prompt",
        "secret",
        "session_token",
        "ssn",
        "token",
    }
)
_SENSITIVE_VALUE_PATTERNS = (
    re.compile(r"(?i)\b(?:bearer|basic)\s+[a-z0-9._~+/=-]{8,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\beyJ[a-zA-Z0-9_-]{8,}\.[a-zA-Z0-9_-]{8,}\.[a-zA-Z0-9_-]{8,}\b"),
    re.compile(r"(?i)\b[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}\b"),
)


class DependencyEdge(ImmutableSchema):
    """One normalized absolute-import edge found by the host scanner."""

    source_root: str = Field(pattern=_IMPORT_ROOT)
    target_root: str = Field(pattern=_IMPORT_ROOT)


class DependencySnapshot(ImmutableSchema):
    """Complete provider-neutral dependency scan supplied to the CI gate."""

    scanned_roots: frozenset[str] = Field(min_length=1)
    edges: tuple[DependencyEdge, ...] = ()

    @model_validator(mode="after")
    def _edges_must_have_scanned_sources(self) -> DependencySnapshot:
        unknown = {
            edge.source_root for edge in self.edges if edge.source_root not in self.scanned_roots
        }
        if unknown:
            raise ValueError(
                "dependency edges reference unscanned source roots: " + ", ".join(sorted(unknown))
            )
        return self


class DependencyDirectionPolicy(ImmutableSchema):
    """Allowed dependency direction for a reusable package family."""

    policy_id: str = Field(pattern=_SAFE_NAME)
    required_source_roots: frozenset[str] = Field(min_length=1)
    forbidden_target_roots: frozenset[str] = Field(min_length=1)


class RedactionConformancePolicy(ImmutableSchema):
    """Privacy rules for cross-capability evidence emitted during delivery."""

    policy_id: str = Field(default="delivery-redaction@v1", pattern=_SAFE_NAME)
    denied_name_fragments: frozenset[str] = _DEFAULT_DENIED_NAMES
    denied_reference_algorithms: frozenset[str] = frozenset(
        {"identity", "none", "plain", "plaintext", "raw"}
    )
    maximum_string_length: int = Field(default=1024, ge=64, le=4096)


class AdoptionConformancePolicy(ImmutableSchema):
    """Expected complete-profile adoption supplied by a consuming workload."""

    policy_id: str = Field(pattern=_SAFE_NAME)
    workload: str = Field(pattern=_SAFE_NAME)
    profile: str = Field(pattern=_SAFE_NAME)
    required_capabilities: frozenset[str] = Field(min_length=1)
    required_integrations: frozenset[str] = frozenset()
    require_live_certification: bool = False


def evidence_schema_gate(
    envelopes: Iterable[EvidenceEnvelope],
    *,
    supported: SchemaVersion = EVIDENCE_SCHEMA_VERSION,
    check_id: str = "delivery-evidence-schema",
) -> CheckEvidence:
    """Require non-empty, compatible, round-trippable evidence envelopes."""

    items = tuple(envelopes)
    failures = 0
    for envelope in items:
        try:
            require_compatible_version(envelope.schema_version, supported=supported)
            restored = EvidenceEnvelope.model_validate_json(envelope.model_dump_json())
            if restored != envelope:
                failures += 1
        except (AttributeError, TypeError, ValueError):
            failures += 1
    return _gate_result(
        check_id,
        passed=bool(items) and failures == 0,
        summary="Delivery evidence schema conformance",
        counts={"checked": len(items), "violations": failures},
    )


def evidence_redaction_gate(
    envelopes: Iterable[EvidenceEnvelope],
    *,
    policy: RedactionConformancePolicy = RedactionConformancePolicy(),
    check_id: str = "delivery-evidence-redaction",
) -> CheckEvidence:
    """Reject likely secrets, PII, raw identities, prompts, and payloads."""

    items = tuple(envelopes)
    violations = 0
    denied_names = tuple(fragment.lower() for fragment in policy.denied_name_fragments)
    for envelope in items:
        for attribute in envelope.attributes:
            normalized_name = attribute.name.lower().replace("-", "_")
            if any(fragment in normalized_name for fragment in denied_names):
                violations += 1
            violations += sum(
                _unsafe_string(value, maximum_length=policy.maximum_string_length)
                for value in _string_values(attribute.value)
            )
        for reference in envelope.references:
            if reference.algorithm.lower() in policy.denied_reference_algorithms:
                violations += 1
            violations += int(
                _unsafe_string(reference.value, maximum_length=policy.maximum_string_length)
            )
    return _gate_result(
        check_id,
        passed=bool(items) and violations == 0,
        summary="Delivery evidence redaction conformance",
        counts={"checked": len(items), "violations": violations},
        policy_id=policy.policy_id,
    )


def dependency_direction_gate(
    snapshot: DependencySnapshot,
    *,
    policy: DependencyDirectionPolicy,
    check_id: str = "delivery-dependency-direction",
) -> CheckEvidence:
    """Require a complete scan and reject forbidden reverse dependencies."""

    missing = policy.required_source_roots - snapshot.scanned_roots
    violations = sum(
        edge.source_root in policy.required_source_roots
        and edge.target_root in policy.forbidden_target_roots
        for edge in snapshot.edges
    )
    return _gate_result(
        check_id,
        passed=not missing and violations == 0,
        summary="Delivery dependency direction conformance",
        counts={
            "scanned": len(snapshot.scanned_roots),
            "missing": len(missing),
            "violations": violations,
        },
        policy_id=policy.policy_id,
    )


def full_adoption_gate(
    manifest: Mapping[str, Any],
    *,
    policy: AdoptionConformancePolicy,
    check_id: str = "delivery-full-adoption",
) -> CheckEvidence:
    """Verify a host-supplied complete adoption manifest without importing it."""

    violations = _adoption_violations(manifest, policy)
    return _gate_result(
        check_id,
        passed=violations == 0,
        summary="Full workload adoption conformance",
        counts={
            "required_capabilities": len(policy.required_capabilities),
            "required_integrations": len(policy.required_integrations),
            "violations": violations,
        },
        policy_id=policy.policy_id,
    )


def _adoption_violations(
    manifest: Mapping[str, Any],
    policy: AdoptionConformancePolicy,
) -> int:
    violations = 0
    if manifest.get("contract") != "agentic.harness.adoption@v2":
        violations += 1
    if manifest.get("application") != policy.workload:
        violations += 1
    if manifest.get("profile") != policy.profile:
        violations += 1

    capabilities = manifest.get("capabilities")
    capability_by_name: dict[str, Mapping[str, Any]] = {}
    if isinstance(capabilities, list):
        for item in capabilities:
            if isinstance(item, Mapping) and isinstance(item.get("name"), str):
                name = str(item["name"])
                if name in capability_by_name:
                    violations += 1
                capability_by_name[name] = item
    else:
        violations += 1
    for name in policy.required_capabilities:
        item = capability_by_name.get(name)
        adoption = item.get("adoption") if item is not None else None
        if not isinstance(adoption, Mapping):
            violations += 1
            continue
        violations += sum(
            adoption.get(stage) is not True
            for stage in ("installed", "configured", "wired", "tested")
        )
        if policy.require_live_certification and adoption.get("live_certified") is not True:
            violations += 1

    integrations = manifest.get("integrations")
    integration_by_name: dict[str, Mapping[str, Any]] = {}
    if isinstance(integrations, list):
        for item in integrations:
            if isinstance(item, Mapping) and isinstance(item.get("name"), str):
                name = str(item["name"])
                if name in integration_by_name:
                    violations += 1
                integration_by_name[name] = item
                if item.get("required") is True and item.get("complete") is not True:
                    violations += 1
    else:
        violations += 1
    for name in policy.required_integrations:
        item = integration_by_name.get(name)
        if item is None or item.get("complete") is not True:
            violations += 1

    summary = manifest.get("summary")
    if not isinstance(summary, Mapping) or summary.get("ready") is not True:
        violations += 1
    if policy.require_live_certification and (
        not isinstance(summary, Mapping) or summary.get("live_certified") is not True
    ):
        violations += 1
    return violations


def _gate_result(
    check_id: str,
    *,
    passed: bool,
    summary: str,
    counts: Mapping[str, int],
    policy_id: str | None = None,
) -> CheckEvidence:
    attributes = [
        EvidenceAttribute(name=name, value=str(value)) for name, value in sorted(counts.items())
    ]
    if policy_id is not None:
        attributes.append(EvidenceAttribute(name="policy", value=policy_id))
    return CheckEvidence(
        check_id=check_id,
        status=CheckStatus.PASSED if passed else CheckStatus.FAILED,
        summary=f"{summary}: {'passed' if passed else 'failed'}",
        attributes=tuple(attributes),
    )


def _string_values(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    if isinstance(value, tuple):
        return tuple(item for item in value if isinstance(item, str))
    return ()


def _unsafe_string(value: str, *, maximum_length: int) -> bool:
    return len(value) > maximum_length or any(
        pattern.search(value) is not None for pattern in _SENSITIVE_VALUE_PATTERNS
    )


__all__ = [
    "AdoptionConformancePolicy",
    "DependencyDirectionPolicy",
    "DependencyEdge",
    "DependencySnapshot",
    "RedactionConformancePolicy",
    "dependency_direction_gate",
    "evidence_redaction_gate",
    "evidence_schema_gate",
    "full_adoption_gate",
]
