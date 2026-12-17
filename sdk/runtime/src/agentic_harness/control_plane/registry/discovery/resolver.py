"""Compose AgentCore discovery, the local catalog, and a config fallback.

:class:`RuntimeResolver` implements the resolution order the application's
discovery seam uses, generically:

1. **AgentCore** — when enabled and an adapter is supplied, resolve the record
   from the AWS Agent Registry (by name or by capability search).
2. **Catalog / config** — otherwise (or on miss) fall back to the local
   :class:`~agentic_harness.control_plane.registry.catalog.Registry` and/or a caller-supplied config
   map.
3. ``None`` when nothing yields a value.

The resolver holds no AWS knowledge itself — it delegates to
:class:`~agentic_harness.control_plane.registry.agentcore.AgentCoreRegistryAdapter`. Discovery and
capability search are independently gated so a host reproduces the exact
"registry-first, then config" behavior with the toggles it already has.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from agentic_harness.control_plane.registry.catalog import Registry, RegistryRecordKind
from agentic_harness.control_plane.registry.integrations.observability import (
    RegistryTelemetryHook,
    emit_target,
)
from agentic_harness.control_plane.registry.providers.aws.discovery import AgentCoreRegistryAdapter
from agentic_harness.shared.contracts import SafeReference

EventHook = Callable[..., None]


class RuntimeResolver:
    """Resolve a component's runtime ARN across AgentCore, catalog, and config.

    Args:
        adapter: AgentCore adapter, or ``None`` to skip AWS entirely.
        catalog: Local :class:`Registry` consulted after AgentCore, or ``None``.
        config_arns: Static ``{name: arn}`` fallback map (e.g. from settings).
        discovery_enabled: Gate AgentCore by-name lookup (default off — config only).
        capability_enabled: Gate AgentCore capability search (requires
            ``discovery_enabled``).
        on_event: Optional ``(event, **fields)`` logging hook.
    """

    def __init__(
        self,
        *,
        adapter: AgentCoreRegistryAdapter | None = None,
        catalog: Registry | None = None,
        config_arns: dict[str, str] | None = None,
        discovery_enabled: bool = False,
        capability_enabled: bool = False,
        on_event: EventHook | None = None,
        telemetry_hook: RegistryTelemetryHook | None = None,
        cache_ttl_seconds: int = 60,
    ) -> None:
        self._adapter = adapter
        self._catalog = catalog
        self._config_arns = dict(config_arns or {})
        self._discovery_enabled = discovery_enabled
        self._capability_enabled = capability_enabled
        self._on_event = on_event or (lambda *a, **k: None)
        self._telemetry_hook = telemetry_hook
        self._cache_ttl_seconds = max(0, cache_ttl_seconds)
        self._cache: dict[str, tuple[float, Any]] = {}

    def resolve_runtime_arn(
        self,
        name: str,
        *,
        references: tuple[SafeReference, ...] = (),
    ) -> str | None:
        """Resolve ``name``'s runtime ARN: AgentCore (if on) -> catalog -> config."""
        hit, cached = self._cache_get(name)
        if hit:
            self._emit_resolution(
                name,
                source="cache",
                resolved=cached is not None,
                references=references,
            )
            return cached

        config_arn = self._config_arns.get(name)

        # Default path: discovery off -> catalog then config, no AWS.
        if not (self._discovery_enabled and self._adapter is not None):
            catalog_arn = self._catalog_arn(name)
            arn = catalog_arn or config_arn
            source = "catalog" if catalog_arn else ("config" if config_arn else "none")
            self._on_event(
                "discovery_resolved",
                agent=name,
                source=source,
            )
            self._cache_set(name, arn)
            self._emit_resolution(
                name,
                source=source,
                resolved=arn is not None,
                references=references,
            )
            return arn

        registry_arn = self._adapter.resolve_runtime_arn(name)
        if registry_arn:
            self._on_event("discovery_resolved", agent=name, source="registry")
            self._cache_set(name, registry_arn)
            self._emit_resolution(
                name,
                source="agentcore_registry",
                resolved=True,
                references=references,
            )
            return registry_arn

        catalog_arn = self._catalog_arn(name)
        arn = catalog_arn or config_arn
        source = "catalog" if catalog_arn else ("config" if config_arn else "none")
        self._on_event(
            "discovery_resolved",
            agent=name,
            source=source,
        )
        self._cache_set(name, arn)
        self._emit_resolution(
            name,
            source=source,
            resolved=arn is not None,
            references=references,
        )
        return arn

    def resolve_by_capability(
        self,
        query: str,
        *,
        filters: dict | None = None,
        references: tuple[SafeReference, ...] = (),
    ) -> str | None:
        """Resolve a runtime ARN by AgentCore capability search (when enabled)."""
        cache_key = f"cap::{query}::{sorted((filters or {}).items())!r}"
        hit, cached = self._cache_get(cache_key)
        if hit:
            self._emit_resolution(
                None,
                target_kind="runtime",
                source="cache",
                resolved=cached is not None,
                references=references,
            )
            return cached
        if not (self._discovery_enabled and self._capability_enabled and self._adapter is not None):
            self._cache_set(cache_key, None)
            self._emit_resolution(
                None,
                target_kind="runtime",
                source="disabled",
                resolved=False,
                reason_code="capability_discovery_disabled",
                references=references,
            )
            return None
        arn = self._adapter.search_runtime_arn(query, filters=filters)
        self._on_event(
            "discovery_capability_resolved",
            source="registry_search" if arn else "none",
        )
        self._cache_set(cache_key, arn)
        self._emit_resolution(
            None,
            target_kind="runtime",
            source="agentcore_registry",
            resolved=arn is not None,
            reason_code=None if arn else "target_not_found",
            references=references,
        )
        return arn

    def resolve_target_by_capability(
        self,
        query: str,
        *,
        filters: dict | None = None,
        references: tuple[SafeReference, ...] = (),
    ) -> tuple[str, str] | None:
        """Resolve ``(target_name, arn)`` by AgentCore capability search (when enabled)."""
        cache_key = f"capt::{query}::{sorted((filters or {}).items())!r}"
        hit, cached = self._cache_get(cache_key)
        if hit:
            self._emit_resolution(
                cached[0] if cached else None,
                source="cache",
                resolved=cached is not None,
                references=references,
            )
            return cached
        if not (self._discovery_enabled and self._capability_enabled and self._adapter is not None):
            self._cache_set(cache_key, None)
            self._emit_resolution(
                None,
                source="disabled",
                resolved=False,
                reason_code="capability_discovery_disabled",
                references=references,
            )
            return None
        result = self._adapter.search_target(query, filters=filters)
        self._on_event(
            "discovery_capability_target_resolved",
            target=result[0] if result else "",
            source="registry_search" if result else "none",
        )
        self._cache_set(cache_key, result)
        self._emit_resolution(
            result[0] if result else None,
            source="agentcore_registry",
            resolved=result is not None,
            reason_code=None if result else "target_not_found",
            references=references,
        )
        return result

    def invalidate(self) -> None:
        """Drop memoized resolution decisions after topology changes."""

        self._cache.clear()
        if self._adapter is not None:
            self._adapter.invalidate()

    def _cache_get(self, key: str) -> tuple[bool, Any]:
        item = self._cache.get(key)
        if item is None:
            return False, None
        expires_at, value = item
        if expires_at < time.monotonic():
            self._cache.pop(key, None)
            return False, None
        return True, value

    def _cache_set(self, key: str, value: Any) -> None:
        if self._cache_ttl_seconds <= 0:
            return
        self._cache[key] = (
            time.monotonic() + self._cache_ttl_seconds,
            value,
        )

    def _catalog_arn(self, name: str) -> str | None:
        if self._catalog is None:
            return None
        for kind in (RegistryRecordKind.RUNTIME, RegistryRecordKind.AGENT):
            record = self._catalog.get(kind, name)
            if record and record.ref:
                return record.ref
        return None

    def _emit_resolution(
        self,
        name: str | None,
        *,
        source: str,
        resolved: bool,
        references: tuple[SafeReference, ...],
        target_kind: str = "agent",
        reason_code: str | None = None,
    ) -> None:
        emit_target(
            self._telemetry_hook,
            "registry.target.resolved",
            target_kind=target_kind,
            target_name=name,
            source=source,
            outcome="resolved" if resolved else "not_found",
            reason_code=reason_code if reason_code else (None if resolved else "target_not_found"),
            references=references,
        )
