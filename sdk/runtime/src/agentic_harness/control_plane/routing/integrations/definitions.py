"""Compatibility facade for Gateway and Registry route projections."""

from agentic_harness.control_plane.routing.integrations.gateway.definitions import (
    gateway_inference_definition,
    route_targets_from_config,
    split_versioned_ref,
)
from agentic_harness.control_plane.routing.integrations.registry import (
    model_target_manifest,
    registry_records_for_target,
)

__all__ = [
    "gateway_inference_definition",
    "model_target_manifest",
    "registry_records_for_target",
    "route_targets_from_config",
    "split_versioned_ref",
]
