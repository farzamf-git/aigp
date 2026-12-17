"""Adapter from health events to the reusable observability API."""

from __future__ import annotations

from typing import Any


class HealthObservabilityHook:
    def __init__(self, instrumentation: Any) -> None:
        self._instrumentation = instrumentation
        try:
            from agentic_harness.shared.observability import MetricDefinition, MetricKind

            self._signal_metric = MetricDefinition(
                name="agentic.health.signals",
                kind=MetricKind.COUNTER,
                description="Current health evidence published by component monitors",
                allowed_dimensions=frozenset(
                    {
                        "component_type",
                        "application",
                        "environment",
                        "region",
                        "facet",
                        "status",
                    }
                ),
                max_dimensions=6,
            )
        except ImportError:
            self._signal_metric = "agentic.health.signals"

    def __call__(self, name: str, attributes: dict[str, Any]) -> None:
        self._instrumentation.event(name, attributes=attributes)
        self._instrumentation.counter(
            self._signal_metric,
            attributes={
                key: attributes[key]
                for key in (
                    "component_type",
                    "application",
                    "environment",
                    "region",
                    "facet",
                    "status",
                )
                if key in attributes
            },
        )
