from __future__ import annotations

import asyncio
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from agentic_harness.execution.cache import (
    AsyncExactCache,
    AsyncSemanticCache,
    BackendRole,
    BackendRoleBinding,
    BackendRoleBindings,
    CacheClass,
    CacheEvidence,
    CacheIntegration,
    CacheKeyFactory,
    CachePolicy,
    CacheScope,
    ExactCache,
    FillLease,
    FillLeaseStatus,
    InMemoryCacheBackend,
    InMemorySemanticBackend,
    ProductionCacheProfile,
    SemanticCache,
    SemanticCacheMode,
    SemanticQuery,
)
from agentic_harness.execution.cache.exact import ExactCache as OwnedExactCache
from agentic_harness.execution.cache.semantic import SemanticCache as OwnedSemanticCache
from agentic_harness.execution.cache.service import ExactCache as LegacyExactCache

SECRET = b"o" * 32
ROOT = Path(__file__).parents[3]


def _key(cache_class: CacheClass = CacheClass.EXTRACTION):
    return CacheKeyFactory(SECRET).build(
        cache_class=cache_class,
        scope=CacheScope.public("ownership"),
        material={"version": 1},
    )


def test_compatibility_exports_resolve_to_owned_implementations() -> None:
    assert LegacyExactCache is OwnedExactCache
    assert ExactCache is OwnedExactCache
    assert SemanticCache is OwnedSemanticCache


def test_valkey_extra_is_convenient_but_adapter_remains_injection_only() -> None:
    package = tomllib.loads((ROOT / "sdk" / "runtime" / "pyproject.toml").read_text())
    assert package["project"]["optional-dependencies"]["valkey"] == ["redis>=8.1.0,<9"]

    source = (
        ROOT
        / "sdk"
        / "runtime"
        / "src"
        / "agentic_harness"
        / "execution"
        / "cache"
        / "backends"
        / "valkey"
        / "backend.py"
    ).read_text()
    assert "import redis" not in source


@pytest.mark.asyncio
async def test_async_adapters_keep_blocking_cache_apis_awaitable() -> None:
    exact = AsyncExactCache(ExactCache(InMemoryCacheBackend()))
    key = _key()
    policy = CachePolicy(cache_class=CacheClass.EXTRACTION, ttl_seconds=60)

    written = await exact.get_or_load(key, policy, lambda: {"value": 7})
    hit = await exact.get(key, policy)
    assert written.value == {"value": 7}
    assert hit.value == {"value": 7}

    semantic_key = _key(CacheClass.SEMANTIC)
    query = SemanticQuery(
        key=semantic_key,
        embedding=(1.0, 0.0),
        similarity_threshold=0.8,
    )
    semantic = AsyncSemanticCache(SemanticCache(InMemorySemanticBackend()))
    await semantic.put(query, semantic_key, {"answer": "cached"}, ttl_seconds=60)
    result = await semantic.lookup(query, mode=SemanticCacheMode.SERVE)
    assert result.value == {"answer": "cached"}

    # Yielding here also catches adapters that accidentally return a bare value.
    await asyncio.sleep(0)


def test_production_profile_injects_one_authorizer_evidence_and_event_boundary() -> None:
    actions: list[str] = []
    events = []
    evidence = CacheEvidence(journey_id="journey-ref")
    integration = CacheIntegration(
        authorize=lambda action, _key, supplied: actions.append(
            f"{action}:{supplied.journey_id if supplied else 'none'}"
        ),
        evidence_provider=lambda: evidence,
        event_hook=events.append,
    )

    exact_backend = InMemoryCacheBackend()
    exact_backend.name = "dynamodb"  # type: ignore[misc]
    semantic_backend = InMemorySemanticBackend()
    semantic_backend.name = "valkey-semantic"  # type: ignore[misc]
    profile = ProductionCacheProfile(
        exact_backend=exact_backend,
        semantic_backend=semantic_backend,
        integration=integration,
        bindings=BackendRoleBindings(
            bindings=(
                BackendRoleBinding(
                    role=BackendRole.EXACT,
                    backend="dynamodb",
                    persistent=True,
                    distributed=True,
                ),
                BackendRoleBinding(
                    role=BackendRole.SEMANTIC_RESPONSE,
                    backend="valkey-semantic",
                    persistent=False,
                    distributed=True,
                ),
            )
        ),
    )

    profile.exact_cache().get(
        _key(),
        CachePolicy(cache_class=CacheClass.EXTRACTION, ttl_seconds=60),
    )
    semantic_key = _key(CacheClass.SEMANTIC)
    profile.semantic_cache().lookup(
        SemanticQuery(
            key=semantic_key,
            embedding=(1.0, 0.0),
            similarity_threshold=0.8,
        ),
        mode=SemanticCacheMode.SERVE,
    )

    assert actions == ["cache:read:journey-ref", "cache:read:journey-ref"]
    assert all(event.evidence == evidence for event in events)


def test_backend_bindings_and_fill_leases_fail_closed() -> None:
    with pytest.raises(ValidationError, match="unique"):
        BackendRoleBindings(
            bindings=(
                BackendRoleBinding(
                    role=BackendRole.EXACT,
                    backend="dynamodb",
                    persistent=True,
                    distributed=True,
                ),
                BackendRoleBinding(
                    role=BackendRole.EXACT,
                    backend="memory",
                    persistent=False,
                    distributed=False,
                ),
            )
        )

    now = datetime(2026, 9, 21, tzinfo=UTC)
    lease = FillLease(
        status=FillLeaseStatus.ACQUIRED,
        key_digest=_key().diagnostic_digest,
        owner_token="runtime-opaque-owner",
        fence=1,
        expires_at=now + timedelta(seconds=30),
    )
    assert lease.fence == 1

    with pytest.raises(ValidationError, match="require owner"):
        FillLease(
            status=FillLeaseStatus.ACQUIRED,
            key_digest=_key().diagnostic_digest,
        )
