"""Portable trusted-filter evaluation shared by governance and local providers."""

from __future__ import annotations

from typing import Any

from agentic_harness.execution.rag.contracts import FilterOperator, TrustedFilter


def filters_match(metadata: dict[str, Any], filters: tuple[TrustedFilter, ...]) -> bool:
    """Return whether metadata satisfies every mandatory trusted predicate."""

    return all(filter_matches(metadata, item) for item in filters)


def filter_matches(metadata: dict[str, Any], item: TrustedFilter) -> bool:
    """Evaluate one portable predicate without provider-specific syntax."""

    actual = metadata.get(item.key)
    if item.operator is FilterOperator.EQUALS:
        return actual == item.value
    if item.operator is FilterOperator.NOT_EQUALS:
        return actual != item.value
    if item.operator is FilterOperator.IN:
        return actual in item.value
    if item.operator is FilterOperator.NOT_IN:
        return actual not in item.value
    if item.operator is FilterOperator.CONTAINS:
        if isinstance(actual, str):
            return isinstance(item.value, str) and item.value in actual
        return isinstance(actual, (tuple, list, set, frozenset)) and item.value in actual
    return False


__all__ = ["filter_matches", "filters_match"]
