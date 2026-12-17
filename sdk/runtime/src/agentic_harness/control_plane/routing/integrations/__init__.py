"""Optional integrations with Gateway, Registry, and Observability."""

from importlib import import_module

from agentic_harness.control_plane.routing.integrations.observability import (
    RoutingEvidenceSink,
    RoutingObservability,
)

_OPTIONAL_EXPORTS = {
    "apply_inference_target": "agentic_harness.control_plane.routing.integrations.gateway.interceptor",
    "apply_target": "agentic_harness.control_plane.routing.integrations.gateway.interceptor",
    "gateway_inference_definition": "agentic_harness.control_plane.routing.integrations.gateway.definitions",
    "make_interceptor_handler": "agentic_harness.control_plane.routing.integrations.gateway.interceptor",
    "model_target_manifest": "agentic_harness.control_plane.routing.integrations.registry",
    "registry_records_for_target": "agentic_harness.control_plane.routing.integrations.registry",
    "request_from_event": "agentic_harness.control_plane.routing.integrations.gateway.interceptor",
    "route_targets_from_config": "agentic_harness.control_plane.routing.integrations.gateway.definitions",
    "split_versioned_ref": "agentic_harness.control_plane.routing.integrations.gateway.definitions",
}


def __getattr__(name: str):
    """Load an optional integration only when a consumer requests it."""

    module_name = _OPTIONAL_EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(name)
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value


__all__ = [
    "RoutingEvidenceSink",
    "RoutingObservability",
    *_OPTIONAL_EXPORTS,
]
