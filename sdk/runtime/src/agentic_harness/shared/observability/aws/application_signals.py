"""Compatibility facade for Application Signals specifications."""

from agentic_harness.shared.observability.integrations.aws.application_signals import (
    ApplicationSignalsSpec,
    ServiceDiscoveryMode,
    ServiceLevelIndicatorKind,
    ServiceLevelObjectiveSpec,
)

__all__ = [
    "ApplicationSignalsSpec",
    "ServiceDiscoveryMode",
    "ServiceLevelIndicatorKind",
    "ServiceLevelObjectiveSpec",
]
