"""Provider-neutral vulnerability exception lifecycle and matching."""

from __future__ import annotations

import copy
from collections.abc import Iterable, Mapping
from datetime import date

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema

_ARTIFACT_SOURCE_PROPERTIES = frozenset(
    {
        "agentic:artifact:source",
        "amazon:inspector:sbom_scanner:source",
    }
)


class VulnerabilityException(ImmutableSchema):
    """One exact, owned, expiring exception for a scanned component."""

    vulnerability_id: str = Field(min_length=1, max_length=256)
    component_name: str = Field(min_length=1, max_length=512)
    component_version: str = Field(min_length=1, max_length=256)
    component_path: str = Field(min_length=1, max_length=2048)
    rationale: str = Field(min_length=1, max_length=2048)
    source: str = Field(min_length=1, max_length=2048)
    owner: str = Field(min_length=1, max_length=256)
    expires_on: date


class AppliedVulnerabilityException(ImmutableSchema):
    """Bounded evidence proving which exact exception was applied."""

    vulnerability_id: str
    component: str
    version: str
    component_path: str
    expires_on: date
    source: str
    owner: str


class ArtifactSourceAttestation(ImmutableSchema):
    """Trusted build-time source bound to exact scanner-reported paths.

    This attestation is emitted by the preparation step that materialized an
    external artifact. It is deliberately separate from the VEX statement so a
    workload cannot make an exception applicable merely by naming a source in
    its exception manifest.
    """

    source: str = Field(min_length=1, max_length=2048)
    component_paths: tuple[str, ...] = Field(min_length=1)


def _property_values(
    document: Mapping[str, object],
    *,
    names: frozenset[str],
) -> frozenset[str]:
    """Return non-empty values for exact named CycloneDX properties."""

    return frozenset(
        str(property_.get("value"))
        for property_ in document.get("properties") or ()
        if isinstance(property_, Mapping)
        and property_.get("name") in names
        and property_.get("value")
    )


def bind_artifact_source_attestations(
    components: Iterable[Mapping[str, object]],
    attestations: Iterable[ArtifactSourceAttestation],
) -> tuple[dict[str, object], ...]:
    """Attach trusted source evidence only to exact scanner-reported paths."""

    source_by_path: dict[str, set[str]] = {}
    for attestation in attestations:
        for component_path in attestation.component_paths:
            if not component_path:
                raise ValueError("artifact source attestation paths must be non-empty")
            source_by_path.setdefault(component_path, set()).add(attestation.source)

    bound: list[dict[str, object]] = []
    for raw_component in components:
        component = copy.deepcopy(dict(raw_component))
        paths = _property_values(
            component,
            names=frozenset({"amazon:inspector:sbom_scanner:path"}),
        )
        attested_sources = {source for path in paths for source in source_by_path.get(path, ())}
        if attested_sources:
            properties = [
                copy.deepcopy(dict(item))
                for item in component.get("properties") or ()
                if isinstance(item, Mapping)
            ]
            existing_sources = _property_values(
                component,
                names=_ARTIFACT_SOURCE_PROPERTIES,
            )
            properties.extend(
                {
                    "name": "agentic:artifact:source",
                    "value": source,
                }
                for source in sorted(attested_sources - existing_sources)
            )
            component["properties"] = properties
        bound.append(component)
    return tuple(bound)


def apply_vulnerability_exceptions(
    vulnerabilities: Iterable[Mapping[str, object]],
    components: Iterable[Mapping[str, object]],
    exceptions: Iterable[VulnerabilityException],
    *,
    today: date | None = None,
) -> tuple[tuple[dict[str, object], ...], tuple[AppliedVulnerabilityException, ...]]:
    """Apply only exact, unexpired exception statements to matching findings."""

    effective_date = today or date.today()
    by_ref = {
        str(component.get("bom-ref")): component
        for component in components
        if component.get("bom-ref")
    }
    exception_list = tuple(exceptions)
    expired = tuple(item for item in exception_list if item.expires_on < effective_date)
    if expired:
        identifiers = ", ".join(sorted(item.vulnerability_id for item in expired))
        raise ValueError(f"expired vulnerability exception(s): {identifiers}")

    normalized: list[dict[str, object]] = []
    applied: list[AppliedVulnerabilityException] = []
    for vulnerability in vulnerabilities:
        finding = copy.deepcopy(dict(vulnerability))
        finding_id = str(finding.get("id") or "")
        finding_sources = _property_values(
            finding,
            names=_ARTIFACT_SOURCE_PROPERTIES,
        )
        for exception in exception_list:
            if exception.vulnerability_id != finding_id:
                continue
            for affected in finding.get("affects") or ():
                if not isinstance(affected, Mapping):
                    continue
                component = by_ref.get(str(affected.get("ref"))) or {}
                paths = _property_values(
                    component,
                    names=frozenset({"amazon:inspector:sbom_scanner:path"}),
                )
                artifact_sources = finding_sources | _property_values(
                    component,
                    names=_ARTIFACT_SOURCE_PROPERTIES,
                )
                if (
                    str(component.get("name")) == exception.component_name
                    and str(component.get("version")) == exception.component_version
                    and exception.component_path in paths
                    and exception.source in artifact_sources
                ):
                    finding["analysis"] = {
                        "state": "not_affected",
                        "detail": exception.rationale,
                    }
                    applied.append(
                        AppliedVulnerabilityException(
                            vulnerability_id=finding_id,
                            component=exception.component_name,
                            version=exception.component_version,
                            component_path=exception.component_path,
                            expires_on=exception.expires_on,
                            source=exception.source,
                            owner=exception.owner,
                        )
                    )
                    break
            analysis = finding.get("analysis")
            if isinstance(analysis, Mapping) and analysis.get("state") == "not_affected":
                break
        normalized.append(finding)
    return tuple(normalized), tuple(applied)


__all__ = [
    "AppliedVulnerabilityException",
    "ArtifactSourceAttestation",
    "VulnerabilityException",
    "apply_vulnerability_exceptions",
    "bind_artifact_source_attestations",
]
