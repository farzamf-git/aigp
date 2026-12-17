"""Stable instrumentation API backed by an explicit provider integration."""

from agentic_harness.shared.observability.integrations.opentelemetry.instrumentation import (
    Instrumentation,
    instrumentation,
)

__all__ = ["Instrumentation", "instrumentation"]
