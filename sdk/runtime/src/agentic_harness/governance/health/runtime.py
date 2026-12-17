"""Compatibility facade for lifecycle-owned runtime health."""

from agentic_harness.governance.health.lifecycle.runtime import (
    RuntimeHealthResponder,
    RuntimeHeartbeat,
)

__all__ = ["RuntimeHealthResponder", "RuntimeHeartbeat"]
