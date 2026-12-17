"""Normalize equivalent span representations emitted by AWS Transaction Search.

CloudWatch Transaction Search can expose both a direct OpenTelemetry span and
an X-Ray-translated representation of the same logical span. Consumers should
coalesce only equivalent representations; conflicting topology, status,
correlation, identity, or timestamps remain separate so strict evaluators can
surface the duplicate.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

_DEFAULT_TIMESTAMP_FIELDS = (
    "startTimeUnixNano",
    "endTimeUnixNano",
    "durationNano",
)
_DEFAULT_TOPOLOGY_FIELDS = ("name", "parentSpanId")
_DEFAULT_OPTIONAL_EQUIVALENCE_FIELDS = ("status.code",)
_DEFAULT_RICHNESS_FIELDS = (
    "scope_name",
    "instrumentation_scope_name",
    "service_name",
)


@dataclass(frozen=True)
class AwsSpanNormalizationResult:
    """Normalized rows and transparent evidence about every coalescing choice."""

    rows: tuple[dict[str, str], ...]
    raw_span_count: int
    coalesced_equivalent_representation_count: int
    conflicting_duplicate_span_key_count: int

    @property
    def normalized_span_count(self) -> int:
        """Return the number of logical rows retained for strict evaluation."""

        return len(self.rows)

    def summary(self) -> dict[str, int]:
        """Render the stable application evidence shape."""

        return {
            "raw_span_count": self.raw_span_count,
            "normalized_span_count": self.normalized_span_count,
            "coalesced_equivalent_representation_count": (
                self.coalesced_equivalent_representation_count
            ),
            "conflicting_duplicate_span_key_count": (
                self.conflicting_duplicate_span_key_count
            ),
        }


def _optional_values_match(
    left: Mapping[str, str],
    right: Mapping[str, str],
    field: str,
) -> bool:
    left_value = left.get(field)
    right_value = right.get(field)
    return not left_value or not right_value or left_value == right_value


def _optional_integer(row: Mapping[str, str], field: str) -> int | None:
    value = row.get(field)
    return None if value in (None, "") else int(value)


def _equivalent(
    left: Mapping[str, str],
    right: Mapping[str, str],
    *,
    topology_fields: Sequence[str],
    optional_equivalence_fields: Sequence[str],
    timestamp_fields: Sequence[str],
    timestamp_tolerance_nano: int,
) -> bool:
    if any(
        (left.get(field) or "") != (right.get(field) or "")
        for field in topology_fields
    ):
        return False
    if any(
        not _optional_values_match(left, right, field)
        for field in optional_equivalence_fields
    ):
        return False
    for field in timestamp_fields:
        left_value = _optional_integer(left, field)
        right_value = _optional_integer(right, field)
        if left_value is None or right_value is None:
            return False
        if abs(left_value - right_value) > timestamp_tolerance_nano:
            return False
    return True


def _richness(row: Mapping[str, str], fields: Sequence[str]) -> tuple[int, int]:
    return (
        sum(bool(row.get(field)) for field in fields),
        sum(bool(value) for value in row.values()),
    )


def _merge_equivalent(
    retained: Mapping[str, str],
    candidate: Mapping[str, str],
    *,
    richness_fields: Sequence[str],
) -> dict[str, str]:
    """Prefer the richer representation while preserving complementary values."""

    richer, other = (
        (candidate, retained)
        if _richness(candidate, richness_fields) > _richness(retained, richness_fields)
        else (retained, candidate)
    )
    merged = dict(richer)
    for field, value in other.items():
        if value and not merged.get(field):
            merged[field] = value
    return merged


def normalize_transaction_search_span_rows(
    rows: Iterable[Mapping[str, str]],
    *,
    identity_and_correlation_fields: Sequence[str] = (),
    timestamp_tolerance_nano: int = 1_000_000,
    trace_id_field: str = "traceId",
    span_id_field: str = "spanId",
    topology_fields: Sequence[str] = _DEFAULT_TOPOLOGY_FIELDS,
    timestamp_fields: Sequence[str] = _DEFAULT_TIMESTAMP_FIELDS,
    richness_fields: Sequence[str] = _DEFAULT_RICHNESS_FIELDS,
) -> AwsSpanNormalizationResult:
    """Coalesce equivalent direct-OTLP/X-Ray rows without masking conflicts."""

    if timestamp_tolerance_nano < 0:
        raise ValueError("timestamp_tolerance_nano must be non-negative")
    materialized = tuple(dict(row) for row in rows)
    optional_fields = tuple(
        dict.fromkeys(
            (*_DEFAULT_OPTIONAL_EQUIVALENCE_FIELDS, *identity_and_correlation_fields)
        )
    )
    normalized: list[dict[str, str]] = []
    indexes_by_key: dict[tuple[str, str], list[int]] = {}
    coalesced = 0
    conflicting_keys: set[tuple[str, str]] = set()

    for row in materialized:
        key = (
            str(row.get(trace_id_field) or "").lower(),
            str(row.get(span_id_field) or "").lower(),
        )
        matching_indexes = indexes_by_key.get(key, ()) if all(key) else ()
        equivalent_index = next(
            (
                index
                for index in matching_indexes
                if _equivalent(
                    normalized[index],
                    row,
                    topology_fields=topology_fields,
                    optional_equivalence_fields=optional_fields,
                    timestamp_fields=timestamp_fields,
                    timestamp_tolerance_nano=timestamp_tolerance_nano,
                )
            ),
            None,
        )
        if equivalent_index is not None:
            normalized[equivalent_index] = _merge_equivalent(
                normalized[equivalent_index],
                row,
                richness_fields=richness_fields,
            )
            coalesced += 1
            continue
        if matching_indexes:
            conflicting_keys.add(key)
        indexes_by_key.setdefault(key, []).append(len(normalized))
        normalized.append(row)

    return AwsSpanNormalizationResult(
        rows=tuple(normalized),
        raw_span_count=len(materialized),
        coalesced_equivalent_representation_count=coalesced,
        conflicting_duplicate_span_key_count=len(conflicting_keys),
    )
