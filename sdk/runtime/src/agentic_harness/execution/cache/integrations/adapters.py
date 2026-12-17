"""Optional, dependency-free adapters for other AIGP capabilities."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from agentic_harness.execution.cache.contracts.models import (
    CacheEntry,
    CacheEvent,
    CacheKey,
    CacheScope,
)
from agentic_harness.execution.cache.keying.factory import CacheKeyFactory


def _read(value: Any, *path: str) -> Any:
    current = value
    for part in path:
        if current is None:
            return None
        if isinstance(current, Mapping):
            current = current.get(part)
        else:
            current = getattr(current, part, None)
    return current


def _digest_if_present(factory: CacheKeyFactory, kind: str, value: Any) -> str | None:
    if value is None or value == "":
        return None
    return factory.digest_reference(kind, value)


def scope_from_identity(
    identity: Any,
    factory: CacheKeyFactory,
    *,
    namespace: str,
    allow_shared: bool = False,
) -> CacheScope:
    """Build a safe scope from an `agentic_harness.shared.identity` context or look-alike."""
    authority_id = _read(identity, "job", "authority_id")
    authority_version = _read(identity, "job", "authority_version")
    authority = (
        {"id": authority_id, "version": authority_version} if authority_id is not None else None
    )
    digests = {
        "tenant_digest": _digest_if_present(
            factory, "tenant", _read(identity, "principal", "tenant_id")
        ),
        "subject_digest": _digest_if_present(
            factory, "subject", _read(identity, "principal", "subject_key")
        ),
        "agent_digest": _digest_if_present(factory, "agent", _read(identity, "agent", "agent_id")),
        "workload_digest": _digest_if_present(
            factory, "workload", _read(identity, "workload", "workload_id")
        ),
        "job_digest": _digest_if_present(factory, "job", _read(identity, "job", "job_id")),
        "authority_digest": _digest_if_present(factory, "authority", authority),
    }
    if not any(digests.values()):
        if allow_shared:
            return CacheScope.public(namespace)
        raise ValueError("identity context contains no cache-scoping references")
    return CacheScope.private(namespace, **digests)


def scope_from_identity_evidence(
    evidence: Any,
    factory: CacheKeyFactory,
    *,
    namespace: str,
    allow_shared: bool = False,
) -> CacheScope:
    """Build a version/target-aware private scope from safe evidence references."""

    authority = {
        "ref": _read(evidence, "authority_ref"),
        "version": _read(evidence, "authority_version"),
    }
    digests = {
        "tenant_digest": _digest_if_present(factory, "tenant", _read(evidence, "tenant_ref")),
        "subject_digest": _digest_if_present(
            factory, "principal", _read(evidence, "principal_ref")
        ),
        "agent_digest": _digest_if_present(factory, "agent", _read(evidence, "agent_ref")),
        "workload_digest": _digest_if_present(factory, "workload", _read(evidence, "workload_ref")),
        "job_digest": _digest_if_present(factory, "job", _read(evidence, "job_ref")),
        "authority_digest": _digest_if_present(factory, "authority", authority),
        "target_digest": _digest_if_present(factory, "target", _read(evidence, "target_ref")),
        "policy_digest": _digest_if_present(factory, "policy", _read(evidence, "policy_ref")),
        "contract_digest": _digest_if_present(factory, "contract", _read(evidence, "contract_ref")),
        "release_digest": _digest_if_present(factory, "release", _read(evidence, "release_ref")),
    }
    if not any(digests.values()):
        if allow_shared:
            return CacheScope.public(namespace)
        raise ValueError("identity evidence contains no cache-scoping references")
    return CacheScope.private(namespace, **digests)


def reference_digest(reference: Any, factory: CacheKeyFactory, *, kind: str) -> str:
    """Digest a prompt/contract reference without reading prompt or schema content."""
    if isinstance(reference, str):
        safe_reference: Any = reference
    else:
        compact_ref = _read(reference, "ref")
        if compact_ref:
            safe_reference = compact_ref
        else:
            fields = {
                "name": _read(reference, "name"),
                "version": _read(reference, "version"),
                "sha256": _read(reference, "sha256"),
                "source": _read(reference, "source"),
            }
            safe_reference = {key: value for key, value in fields.items() if value is not None}
            if not safe_reference:
                raise ValueError("reference has no safe name/version/hash fields")
    return factory.digest_reference(kind, safe_reference)


class ContractValidationHook:
    """Adapt a callable or Pydantic-style schema into a cache validator."""

    def __init__(self, contract: Any) -> None:
        if not callable(contract) and not callable(getattr(contract, "model_validate", None)):
            raise TypeError("contract must be callable or expose model_validate")
        self._contract = contract

    def __call__(self, value: Any, _key: CacheKey, _entry: CacheEntry | None) -> bool:
        try:
            model_validate = getattr(self._contract, "model_validate", None)
            if callable(model_validate):
                model_validate(value)
                return True
            result = self._contract(value)
            return result if isinstance(result, bool) else True
        except Exception:
            return False


class AgenticObservabilityHook:
    """Translate cache events to an `agentic_harness.shared.observability.Instrumentation` API."""

    def __init__(
        self,
        instrumentation: Any,
        *,
        include_diagnostic_digest: bool = False,
    ) -> None:
        self._instrumentation = instrumentation
        self._include_digest = include_diagnostic_digest

    def __call__(self, event: CacheEvent) -> None:
        outcome = event.outcome
        attributes: dict[str, str | bool] = {
            "cache.class": outcome.cache_class.value,
            "cache.status": outcome.status.value,
            "cache.backend": outcome.backend,
            "cache.reason": outcome.reason,
            "cache.coalesced": outcome.coalesced,
        }
        if self._include_digest and outcome.key_digest:
            attributes["cache.key_digest"] = outcome.key_digest
        if event.evidence is not None:
            attributes.update(event.evidence.as_event_attributes())
        self._instrumentation.event(event.operation, attributes=attributes)
        self._instrumentation.counter(
            "agentic.cache.operations",
            attributes={
                "cache.class": outcome.cache_class.value,
                "cache.status": outcome.status.value,
                "cache.backend": outcome.backend,
            },
        )
        self._instrumentation.histogram(
            "agentic.cache.latency",
            outcome.latency_ms,
            attributes={
                "cache.class": outcome.cache_class.value,
                "cache.status": outcome.status.value,
                "cache.backend": outcome.backend,
            },
        )


def validation_chain(*validators: Callable[[Any, CacheKey, CacheEntry | None], bool]):
    """Combine host contract, guardrail, and safety validators."""

    def validate(value: Any, key: CacheKey, entry: CacheEntry | None) -> bool:
        return all(validator(value, key, entry) for validator in validators)

    return validate
