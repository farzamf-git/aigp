"""AWS Agent Registry data-plane adapter.

The GA AWS Agent Registry separates its control plane
(``agent-registry-control``) from its discoverable data plane
(``agent-registry``). This adapter owns the data-plane search/browse/read
surface and normalization into provider-neutral discovery results.

Everything AgentCore cannot hold — guardrail bindings, prompt artifacts, local
records — stays in the generic :class:`~agentic_harness.control_plane.registry.catalog.Registry`.

Design:

- **Import-safe:** boto3 is imported lazily inside methods; importing this module
  never touches AWS.
- **Best-effort:** every AWS call is wrapped so a registry problem degrades to
  ``None`` rather than raising, letting a caller fall back to config/catalog.
- **Framework-neutral:** optional ``on_event`` and ``span`` callbacks let a host
  wire its own logging/tracing without this package importing an observability
  library.
"""

from __future__ import annotations

import contextlib
import json
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import unquote, urlparse

from agentic_harness.control_plane.registry.integrations.observability import (
    RegistryTelemetryHook,
    emit_target,
)
from agentic_harness.shared.contracts import SafeReference

# Metadata keys that may carry a runtime ARN in a registry record. Tolerant
# parsing keeps discovery compatible with records created by earlier publishers.
_RUNTIME_ARN_KEYS = ("runtime_arn", "runtimeArn", "agent_runtime_arn", "agentRuntimeArn")

# The A2A agent-card skill tag prefix that carries the runtime ARN.
_RUNTIME_TAG_PREFIX = "runtime:"
_ROLE_TAG_PREFIX = "role:"

# Agent Registry search accepts only its service-defined metadata fields. Host
# metadata such as ``role`` is carried in the A2A card and evaluated locally.
_SUPPORTED_FILTER_FIELDS = frozenset({"name", "recordType", "recordVersion"})
_LOGICAL_FILTER_FIELDS = frozenset({"$and", "$or"})

EventHook = Callable[..., None]
SpanHook = Callable[..., "contextlib.AbstractContextManager[Any]"]


class AgentCoreRegistryError(RuntimeError):
    """Raised only when the caller explicitly opts into strict mode."""


def _noop_span(*_args: Any, **_kwargs: Any) -> contextlib.AbstractContextManager[Any]:
    return contextlib.nullcontext()


class AgentCoreRegistryAdapter:
    """Resolves records from the AWS Agent Registry (best-effort, boto3-lazy).

    ``registry_name`` and ``region`` identify the catalog. ``on_event`` (a
    ``(event, **fields)`` callable) and ``span`` (a context-manager factory) are
    optional host hooks for logging/tracing — omitted, they are no-ops. Resolved
    values are memoized per adapter instance.
    """

    def __init__(
        self,
        registry_name: str,
        region: str,
        *,
        on_event: EventHook | None = None,
        span: SpanHook | None = None,
        telemetry_hook: RegistryTelemetryHook | None = None,
        cache_ttl_seconds: int = 60,
        client_factory: Callable[[str, str], Any] | None = None,
    ) -> None:
        self._registry_name = registry_name
        self._region = region
        self._on_event = on_event or (lambda *a, **k: None)
        self._span = span or _noop_span
        self._telemetry_hook = telemetry_hook
        self._cache_ttl_seconds = max(0, cache_ttl_seconds)
        self._client_factory = client_factory
        self._clients: dict[str, Any] = {}
        self._cache: dict[str, tuple[float, Any]] = {}

    # ── by-name runtime ARN lookup ───────────────────────────────────────────

    def resolve_runtime_arn(
        self,
        name: str,
        *,
        references: tuple[SafeReference, ...] = (),
    ) -> str | None:
        """Return the runtime ARN recorded for ``name``, or ``None``.

        Best-effort: any AWS/botocore/credential error is swallowed (and reported
        via ``on_event``) so the caller can fall back to config.
        """
        cache_key = f"arn::{name}"
        hit, cached = self._cache_get(cache_key)
        if hit:
            self._emit_target(
                name,
                source="cache",
                resolved=cached is not None,
                references=references,
            )
            return cached

        arn: str | None = None
        with self._span("registry.resolve", record=name, registry=self._registry_name):
            arn = self._safe_resolve(name)
        self._cache_set(cache_key, arn)
        self._emit_target(
            name,
            source="agentcore_registry",
            resolved=arn is not None,
            references=references,
        )
        return arn

    def _safe_resolve(self, name: str) -> str | None:
        """Build the control client, read the record's metadata, extract the ARN.

        Any failure — botocore missing, no credentials, client/service error — is
        reported and degraded to ``None`` so discovery never raises.
        """
        try:
            client = self._control_client()
            record = self._record_by_name(client, name)
        except Exception as e:  # noqa: BLE001 - never let discovery raise.
            self._on_event(
                "registry_error",
                record=name,
                error_type=type(e).__name__,
                level="warning",
            )
            return None
        return self._arn_from_record(record) if record else None

    # ── capability search ─────────────────────────────────────────────────────

    def search_runtime_arn(
        self,
        query: str,
        *,
        filters: dict | None = None,
        references: tuple[SafeReference, ...] = (),
    ) -> str | None:
        """Return the top matching record's runtime ARN for a capability query."""
        cache_key = f"cap::{query}::{sorted((filters or {}).items())!r}"
        hit, cached = self._cache_get(cache_key)
        if hit:
            self._emit_target(
                None,
                target_kind="runtime",
                source="cache",
                resolved=cached is not None,
                references=references,
            )
            return cached
        result = self._search(query, filters)
        arn = (
            self._arn_from_search_response(result, client_filters=filters)
            if result is not None
            else None
        )
        self._cache_set(cache_key, arn)
        self._emit_target(
            None,
            target_kind="runtime",
            source="agentcore_registry",
            resolved=arn is not None,
            references=references,
        )
        return arn

    def search_target(
        self,
        query: str,
        *,
        filters: dict | None = None,
        references: tuple[SafeReference, ...] = (),
    ) -> tuple[str, str] | None:
        """Return ``(target_name, runtime_arn)`` for the top capability match."""
        cache_key = f"capt::{query}::{sorted((filters or {}).items())!r}"
        hit, cached = self._cache_get(cache_key)
        if hit:
            self._emit_target(
                cached[0] if cached else None,
                source="cache",
                resolved=cached is not None,
                references=references,
            )
            return cached
        result = self._search(query, filters)
        target = (
            self._target_from_search_response(result, client_filters=filters)
            if result is not None
            else None
        )
        self._cache_set(cache_key, target)
        self._emit_target(
            target[0] if target else None,
            source="agentcore_registry",
            resolved=target is not None,
            references=references,
        )
        return target

    def search(
        self,
        query: str,
        *,
        filters: dict | None = None,
        max_results: int = 10,
    ) -> list[dict[str, Any]]:
        """Return ranked discoverable record summaries.

        Unlike the compatibility ``search_target`` methods, this preserves the
        complete ranked result set for routing, UI, and inventory consumers.
        """

        with self._span("registry.search", registry=self._registry_name):
            try:
                client, operation = self._search_client()
                if client is None:
                    return []
                params: dict[str, Any] = {
                    "registryIds": [self._registry_name],
                    "searchQuery": query,
                    "maxResults": max(1, min(max_results, 20)),
                }
                service_filters = self._service_filters(filters)
                if service_filters:
                    params["filters"] = service_filters
                response = getattr(client, operation)(**params)
                return [
                    record
                    for record in self._records_of(response)
                    if self._matches_client_filters(record, filters)
                ]
            except Exception as error:  # discovery is deliberately best-effort.
                self._on_event(
                    "registry_search_error",
                    error_type=type(error).__name__,
                    error=str(error),  # AWS's code and message verbatim (owner rule: errors unmasked)
                    level="warning",
                )
                return []

    def browse(
        self,
        *,
        record_types: tuple[str, ...] = (),
        descriptor_types: tuple[str, ...] = (),
    ) -> list[dict[str, Any]]:
        """Browse the approved catalog using the GA list data-plane API."""

        try:
            client = self._data_client()
            params: dict[str, Any] = {"registryId": self._registry_name}
            filters = []
            if record_types:
                filters.append({"name": "recordType", "values": list(record_types)})
            if descriptor_types:
                filters.append({"name": "descriptorType", "values": list(descriptor_types)})
            if filters:
                params["filters"] = filters
            if client.can_paginate("list_discoverable_registry_records"):
                pages = client.get_paginator("list_discoverable_registry_records").paginate(
                    **params
                )
            else:
                pages = (client.list_discoverable_registry_records(**params),)
            records: list[dict[str, Any]] = []
            for page in pages:
                records.extend(self._records_of(page))
            return records
        except Exception as error:  # discovery remains fail-open to host fallback.
            self._on_event(
                "registry_browse_error",
                error_type=type(error).__name__,
                level="warning",
            )
            return []

    def batch_get(self, record_ids: tuple[str, ...]) -> list[dict[str, Any]]:
        """Fetch full approved records in bounded service-sized batches."""

        if not record_ids:
            return []
        try:
            client = self._data_client()
            records: list[dict[str, Any]] = []
            for offset in range(0, len(record_ids), 20):
                response = client.batch_get_discoverable_registry_record(
                    entries=[
                        {
                            "registryId": self._registry_name,
                            "recordIds": list(record_ids[offset : offset + 20]),
                        }
                    ]
                )
                records.extend(self._records_of(response))
            return records
        except Exception as error:  # discovery remains fail-open to host fallback.
            self._on_event(
                "registry_batch_get_error",
                error_type=type(error).__name__,
                level="warning",
            )
            return []

    def invalidate(self) -> None:
        """Clear instance-local discovery memoization after publication changes."""

        self._cache.clear()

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

    def _client(self, service: str):
        if service not in self._clients:
            if self._client_factory is not None:
                self._clients[service] = self._client_factory(service, self._region)
            else:
                import boto3

                self._clients[service] = boto3.client(service, region_name=self._region)
        return self._clients[service]

    # ── internals ─────────────────────────────────────────────────────────────

    def _search(self, query: str, filters: dict | None) -> dict | None:
        with self._span("registry.search", registry=self._registry_name):
            try:
                client, op = self._search_client()
                if client is None:
                    return None
                params: dict = {"registryIds": [self._registry_name], "searchQuery": query}
                service_filters = self._service_filters(filters)
                if service_filters:
                    params["filters"] = service_filters
                return getattr(client, op)(**params)
            except Exception as e:  # noqa: BLE001 - never let discovery raise.
                self._on_event(
                    "registry_search_error",
                    error_type=type(e).__name__,
                    error=str(e),
                    level="warning",
                )
                return None

    def _emit_target(
        self,
        name: str | None,
        *,
        source: str,
        resolved: bool,
        references: tuple[SafeReference, ...],
        target_kind: str = "agent",
    ) -> None:
        emit_target(
            self._telemetry_hook,
            "registry.target.resolved",
            target_kind=target_kind,
            target_name=name,
            source=source,
            outcome="resolved" if resolved else "not_found",
            reason_code=None if resolved else "target_not_found",
            references=references,
        )

    @classmethod
    def _service_filters(cls, filters: dict | None) -> dict | None:
        """Return only filter fields accepted by Agent Registry search.

        Application metadata such as ``role`` is not a service-side filter
        field. Unsupported predicates are removed here and evaluated against the
        returned A2A card by :meth:`_matches_client_filters`.
        """
        if not filters:
            return None
        result: dict = {}
        for key, value in filters.items():
            if key in _SUPPORTED_FILTER_FIELDS:
                # The service needs an operator ({"$eq": ...}); a bare value is a ValidationException.
                result[key] = value if isinstance(value, dict) else {"$eq": value}
            elif key in _LOGICAL_FILTER_FIELDS and isinstance(value, list):
                nested = [
                    sanitized
                    for item in value
                    if isinstance(item, dict)
                    and (sanitized := cls._service_filters(item)) is not None
                ]
                if nested:
                    result[key] = nested
        return result or None

    def _control_client(self):
        """Build the GA Agent Registry control-plane client."""
        client = self._client("agent-registry-control")
        if not hasattr(client, "get_registry_record"):
            raise AgentCoreRegistryError("GA Agent Registry control-plane client is unavailable")
        return client

    def _search_client(self):
        """Return the GA data-plane client and search operation."""
        client = self._data_client()
        op = "search_discoverable_registry_records"
        return (client, op) if hasattr(client, op) else (None, "")

    def _data_client(self):
        return self._client("agent-registry")

    def _record_by_name(self, client, name: str) -> dict:
        """Resolve an exact name to its opaque record id, then fetch the record."""

        params = {
            "registryId": self._registry_name,
            "filters": [{"name": "name", "values": [name]}],
        }
        if getattr(client, "can_paginate", lambda _name: False)("list_registry_records"):
            pages = client.get_paginator("list_registry_records").paginate(**params)
        else:
            pages = (client.list_registry_records(**params),)
        summary = next(
            (item for page in pages for item in self._records_of(page) if item.get("name") == name),
            None,
        )
        if summary is None:
            return {}
        record_id = summary.get("recordId")
        if not record_id:
            arn = summary.get("recordArn")
            record_id = str(arn).rsplit("/", 1)[-1] if arn else None
        if not record_id:
            return summary
        response = client.get_registry_record(
            registryId=self._registry_name,
            recordId=record_id,
        )
        return response.get("registryRecord") or response.get("record") or response

    @classmethod
    def _records_of(cls, resp: dict) -> list[dict]:
        return (
            resp.get("registryRecords")
            or resp.get("records")
            or resp.get("items")
            or resp.get("discoverableRegistryRecords")
            or []
        )

    @classmethod
    def _arn_from_search_response(
        cls, resp: dict, *, client_filters: dict | None = None
    ) -> str | None:
        for rec in cls._records_of(resp):
            if not cls._matches_client_filters(rec, client_filters):
                continue
            arn = cls._arn_from_record(rec)
            if arn:
                return arn
        return None

    @classmethod
    def _target_from_search_response(
        cls, resp: dict, *, client_filters: dict | None = None
    ) -> tuple[str, str] | None:
        for rec in cls._records_of(resp):
            if not cls._matches_client_filters(rec, client_filters):
                continue
            arn = cls._arn_from_record(rec)
            if not arn:
                continue
            target = cls._target_from_agent_card(cls._agent_card_from_record(rec))
            if target:
                return (target, arn)
        return None

    @staticmethod
    def _target_from_agent_card(card: dict) -> str | None:
        """Resolve the advertised Gateway target, falling back to the card name.

        An Agent Registry record name identifies the catalog entry; it does not
        necessarily equal the AgentCore Gateway target. For path-based Runtime
        targets the A2A card URL is authoritative:
        ``https://gateway/<target>/invocations``.
        """
        endpoint = card.get("url")
        if isinstance(endpoint, str):
            segments = [
                unquote(segment) for segment in urlparse(endpoint).path.split("/") if segment
            ]
            if len(segments) >= 2 and segments[-1] == "invocations":
                return segments[-2]
        name = card.get("name")
        return name if isinstance(name, str) and name else None

    @classmethod
    def _matches_client_filters(cls, rec: dict, filters: dict | None) -> bool:
        """Evaluate application metadata filters the AWS API cannot express.

        The generic adapter supports equality, inequality, and membership for
        the A2A card's ``role:<value>`` tag and for any record ``customMetadata``
        field, while leaving service-supported fields to Agent Registry.
        """
        if not filters:
            return True
        for key, predicate in filters.items():
            if key == "$and" and isinstance(predicate, list):
                if not all(
                    cls._matches_client_filters(rec, item)
                    for item in predicate
                    if isinstance(item, dict)
                ):
                    return False
                continue
            if key == "$or" and isinstance(predicate, list):
                candidates = [item for item in predicate if isinstance(item, dict)]
                if candidates and not any(
                    cls._matches_client_filters(rec, item) for item in candidates
                ):
                    return False
                continue
            if key in _SUPPORTED_FILTER_FIELDS:
                continue  # Agent Registry evaluated it (_service_filters)
            # ``role`` is the A2A card's role tag; any other key is a record customMetadata field (the registry's
            # schema owns the names, so none is listed here).
            value = (
                cls._record_role(rec)
                if key == "role"
                else (rec.get("customMetadata") or {}).get(key)
            )
            if isinstance(predicate, str):
                if value != predicate:
                    return False
                continue
            if not isinstance(predicate, dict):
                continue
            if "$eq" in predicate and value != predicate["$eq"]:
                return False
            if "$ne" in predicate and value == predicate["$ne"]:
                return False
            if "$in" in predicate and value not in predicate["$in"]:
                return False
        return True

    @classmethod
    def _record_role(cls, rec: dict) -> str | None:
        """Return the role carried by an A2A ``role:<value>`` skill tag."""
        card = cls._agent_card_from_record(rec)
        for skill in card.get("skills") or []:
            for tag in skill.get("tags") or []:
                if isinstance(tag, str) and tag.startswith(_ROLE_TAG_PREFIX):
                    return tag[len(_ROLE_TAG_PREFIX) :] or None
        return None

    @classmethod
    def _arn_from_record(cls, rec: dict) -> str | None:
        metadata = rec.get("metadata") or {}
        for key in _RUNTIME_ARN_KEYS:
            if metadata.get(key):
                return metadata[key]
        card = cls._agent_card_from_record(rec)
        for skill in card.get("skills") or []:
            for tag in skill.get("tags") or []:
                if isinstance(tag, str) and tag.startswith(_RUNTIME_TAG_PREFIX):
                    arn = tag[len(_RUNTIME_TAG_PREFIX) :]
                    if arn and arn != "unknown":
                        return arn
        return None

    @staticmethod
    def _agent_card_from_record(rec: dict) -> dict:
        descriptors = rec.get("descriptors") or rec.get("descriptor") or {}
        candidates = [
            (descriptors.get("a2aAgentCard") or {}).get("data"),
            ((descriptors.get("a2a") or {}).get("agentCard") or {}).get("inlineContent"),
            rec.get("agentCard"),
        ]
        for cand in candidates:
            if isinstance(cand, dict):
                return cand
            if isinstance(cand, str):
                try:
                    return json.loads(cand)
                except (ValueError, TypeError):
                    continue
        return {}
