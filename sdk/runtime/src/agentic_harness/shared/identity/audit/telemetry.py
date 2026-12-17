"""PII-safe evidence helpers and metric-cardinality enforcement."""

from __future__ import annotations

from typing import Any

FORBIDDEN_METRIC_DIMENSIONS = frozenset(
    {
        "application_id",
        "authority_id",
        "job_id",
        "principal_id",
        "principal_key",
        "request_id",
        "role_arn",
        "session_id",
        "span_id",
        "token_id",
        "trace_id",
        "user_id",
        "workload_arn",
    }
)


def current_trace_ids() -> tuple[str | None, str | None]:
    """Return current OTel trace/span IDs when available, otherwise ``(None, None)``."""
    try:
        from opentelemetry import trace  # type: ignore

        context = trace.get_current_span().get_span_context()
        if not context.is_valid:
            return None, None
        return f"{context.trace_id:032x}", f"{context.span_id:016x}"
    except Exception:  # noqa: BLE001 - optional instrumentation must not break work.
        return None, None


def validate_metric_dimensions(dimensions: dict[str, Any]) -> dict[str, str | int | float | bool]:
    """Reject privacy-sensitive/high-cardinality metric dimensions."""
    normalized: dict[str, str | int | float | bool] = {}
    for key, value in dimensions.items():
        lowered = key.lower()
        if lowered in FORBIDDEN_METRIC_DIMENSIONS or lowered.endswith("_id") or "arn" in lowered:
            raise ValueError(f"high-cardinality identity metric dimension is forbidden: {key}")
        if value is not None and isinstance(value, (str, int, float, bool)):
            normalized[key] = value
    return normalized
