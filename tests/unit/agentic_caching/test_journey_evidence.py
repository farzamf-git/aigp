"""Authorization-first cache effects and privacy-safe evidence."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from agentic_harness.execution.cache import (
    CacheClass,
    CacheEvidence,
    CacheKeyFactory,
    CachePolicy,
    CacheScope,
    CacheStatus,
    ExactCache,
    InMemoryCacheBackend,
    InMemorySemanticBackend,
    SemanticCache,
    SemanticCacheMode,
    SemanticQuery,
)

ROOT = Path(__file__).parents[3]
PACKAGE = ROOT / "blueprints" / "execution" / "cache" / "src" / "agentic_harness.execution.cache"
SECRET = b"e" * 32


def _key(cache_class: CacheClass = CacheClass.EXTRACTION):
    return CacheKeyFactory(SECRET).build(
        cache_class=cache_class,
        scope=CacheScope.public("evidence"),
        material={"opaque": "material"},
    )


def _policy() -> CachePolicy:
    return CachePolicy(cache_class=CacheClass.EXTRACTION, ttl_seconds=60)


def _evidence() -> CacheEvidence:
    return CacheEvidence(
        journey_id="jrn_opaque",
        principal_ref="ref_principal",
        authority_ref="ref_authority",
        authority_version=3,
        decision_ref="ref_decision",
    )


def test_exact_cache_authorizes_before_backend_and_propagates_safe_evidence() -> None:
    order: list[str] = []
    events = []

    class Backend(InMemoryCacheBackend):
        def get(self, key):
            order.append("backend")
            return super().get(key)

    cache = ExactCache(
        Backend(),
        authorize=lambda action, _key, _ctx: order.append(action),
        evidence_provider=_evidence,
        event_hook=events.append,
    )

    result = cache.get(_key(), _policy())

    assert result.outcome.status is CacheStatus.MISS
    assert order == ["cache:read", "backend"]
    assert events[0].operation == "cache.miss"
    assert events[0].evidence == _evidence()
    assert "credential" not in events[0].model_dump_json()
    assert "payload" not in events[0].model_dump_json()


def test_denied_cache_read_write_and_revocation_never_touch_backend() -> None:
    calls: list[str] = []

    class Backend(InMemoryCacheBackend):
        def get(self, key):
            calls.append("get")
            return super().get(key)

        def put(self, entry):
            calls.append("put")
            return super().put(entry)

        def delete(self, key):
            calls.append("delete")
            return super().delete(key)

    def deny(*_args):
        raise PermissionError("denied")

    cache = ExactCache(Backend(), authorize=deny, evidence_provider=_evidence)
    with pytest.raises(PermissionError):
        cache.get(_key(), _policy())
    with pytest.raises(PermissionError):
        cache.put(_key(), _policy(), {"secret": "never encoded"})
    with pytest.raises(PermissionError):
        cache.delete(_key())
    assert calls == []


def test_semantic_revocation_is_authorized_and_emits_a_safe_event() -> None:
    key = _key(CacheClass.SEMANTIC)
    backend = InMemorySemanticBackend()
    events = []
    actions = []
    cache = SemanticCache(
        backend,
        authorize=lambda action, supplied, _ctx: actions.append((action, supplied)),
        evidence_provider=_evidence,
        event_hook=events.append,
    )
    query = SemanticQuery(
        key=key,
        embedding=(1.0, 0.0),
        similarity_threshold=0.8,
    )
    cache.put(query, key, {"answer": "safe"}, ttl_seconds=60)
    assert cache.lookup(query, mode=SemanticCacheMode.SERVE).outcome.status is CacheStatus.HIT
    assert cache.delete(key) is True

    assert actions[-1] == ("cache:revoke", key)
    assert events[-1].operation == "cache.semantic.revocation"
    assert events[-1].evidence == _evidence()


def test_cache_core_keeps_identity_and_observability_optional() -> None:
    forbidden = {
        "agentic_harness.shared.identity",
        "agentic_harness.shared.observability",
        "app",
        "agentic",
    }
    violations = []
    for path in PACKAGE.rglob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                violations.extend(
                    (path.name, root)
                    for root in {alias.name.split(".")[0] for alias in node.names}
                    if root in forbidden
                )
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                if root in forbidden:
                    violations.append((path.name, root))
    assert violations == []
