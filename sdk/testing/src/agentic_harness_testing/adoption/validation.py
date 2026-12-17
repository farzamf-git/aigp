"""Provider-neutral validation for an application's AIGP adoption."""

from __future__ import annotations

import importlib
from collections.abc import Callable, Iterable

from agentic_harness_testing.catalog.errors import CatalogValidationError
from agentic_harness_testing.contracts import ApplicationAdoptionManifest, CapabilityCatalog


def validate_application_adoption(
    manifest: ApplicationAdoptionManifest,
    catalog: CapabilityCatalog,
    *,
    expected_capabilities: Iterable[str] | None = None,
    entrypoint_resolver: Callable[[str, str], object] | None = None,
) -> ApplicationAdoptionManifest:
    """Require exact capability, adapter, and provider-live coverage.

    The reusable validator understands only AIGP capability declarations and
    opaque application evidence probe IDs. By default it resolves only the
    explicitly declared adapter callables; callers may inject an equivalent
    resolver for isolated or sandboxed validation.
    """

    catalog_by_name = {item.capability: item for item in catalog.manifests}
    selected = manifest.capabilities
    unknown = tuple(name for name in selected if name not in catalog_by_name)
    if unknown:
        raise CatalogValidationError(
            "application adoption selects unknown capabilities: " + ", ".join(unknown)
        )

    if expected_capabilities is not None:
        expected = tuple(expected_capabilities)
        if selected != expected:
            missing = sorted(set(expected) - set(selected))
            extra = sorted(set(selected) - set(expected))
            raise CatalogValidationError(
                "application adoption differs from the requested profile; "
                f"missing={missing}, extra={extra}, order_matches={selected == expected}"
            )

    resolver = entrypoint_resolver or _resolve_entrypoint
    invalid_entrypoints: list[str] = []
    for adapter in manifest.adapters:
        try:
            entrypoint = resolver(adapter.module, adapter.entrypoint)
        except (ImportError, AttributeError, RuntimeError, ValueError):
            invalid_entrypoints.append(f"{adapter.module}:{adapter.entrypoint}")
            continue
        if not callable(entrypoint):
            invalid_entrypoints.append(f"{adapter.module}:{adapter.entrypoint}")
    if invalid_entrypoints:
        raise CatalogValidationError(
            "application adapter entrypoints are unavailable or non-callable: "
            + ", ".join(invalid_entrypoints)
        )

    required_live = {
        requirement.requirement_id
        for capability in selected
        for requirement in catalog_by_name[capability].provider_live_requirements
        if requirement.required
    }
    bound_live = {binding.requirement_id for binding in manifest.provider_live_bindings}
    if bound_live != required_live:
        raise CatalogValidationError(
            "application provider-live bindings differ from selected requirements; "
            f"missing={sorted(required_live - bound_live)}, "
            f"extra={sorted(bound_live - required_live)}"
        )
    return manifest


def _resolve_entrypoint(module: str, entrypoint: str) -> object:
    return getattr(importlib.import_module(module), entrypoint)
