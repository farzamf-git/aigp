from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from agentic_harness.execution.cache import (
    CacheClass,
    CacheEntry,
    CacheKeyFactory,
    CachePolicy,
    CacheScope,
    canonical_bytes,
)

SECRET = b"a" * 32


def test_models_are_frozen_and_scope_is_private_by_default() -> None:
    factory = CacheKeyFactory(SECRET)
    scope = CacheScope.private(
        "tools",
        tenant_digest=factory.digest_reference("tenant", "tenant-secret"),
    )
    policy = CachePolicy(cache_class=CacheClass.TOOL, ttl_seconds=60)

    with pytest.raises(ValidationError):
        policy.ttl_seconds = 10
    with pytest.raises(ValidationError):
        CacheScope(namespace="tools")
    with pytest.raises(ValidationError):
        CacheScope(
            namespace="tools",
            shared=True,
            tenant_digest=scope.tenant_digest,
        )


def test_entry_requires_aware_ordered_timestamps() -> None:
    key = CacheKeyFactory(SECRET).build(
        cache_class=CacheClass.EXTRACTION,
        scope=CacheScope.public("public-docs"),
        material={"document": "sha256"},
    )
    now = datetime(2026, 9, 2, tzinfo=UTC)
    entry = CacheEntry(key=key, payload=b"{}", created_at=now, expires_at=now + timedelta(1))
    assert not entry.is_expired(now)
    assert entry.is_expired(entry.expires_at)

    with pytest.raises(ValidationError):
        CacheEntry(key=key, payload=b"{}", created_at=now, expires_at=now)
    with pytest.raises(ValidationError):
        CacheEntry(
            key=key,
            payload=b"{}",
            created_at=datetime(2026, 9, 2),
            expires_at=datetime(2026, 9, 3),
        )


@given(
    st.dictionaries(
        keys=st.text(
            alphabet=st.characters(min_codepoint=97, max_codepoint=122),
            min_size=1,
            max_size=12,
        ),
        values=st.integers(),
        max_size=12,
    )
)
def test_canonical_mapping_is_order_independent(material: dict[str, int]) -> None:
    assert canonical_bytes(material) == canonical_bytes(dict(reversed(list(material.items()))))


@given(st.binary(max_size=1_024))
def test_binary_key_material_never_appears_in_key(blob: bytes) -> None:
    factory = CacheKeyFactory(SECRET)
    key = factory.build(
        cache_class=CacheClass.EXTRACTION,
        scope=CacheScope.public("binary"),
        material={"document": blob},
    )
    assert re.fullmatch(r"[0-9a-f]{64}", key.digest)
    assert len(key.storage_key) < 256


def test_sensitive_binary_marker_is_not_exposed() -> None:
    marker = b"raw-borrower-document-111-22-3333-private"
    key = CacheKeyFactory(SECRET).build(
        cache_class=CacheClass.EXTRACTION,
        scope=CacheScope.public("binary"),
        material={"document": marker},
    )
    assert marker not in key.storage_key.encode()


def test_hmac_keys_are_stable_scoped_and_do_not_expose_pii() -> None:
    raw_email = "borrower@example.com"
    factory = CacheKeyFactory(SECRET)
    other_factory = CacheKeyFactory(b"b" * 32)
    scope = CacheScope.private(
        "credit",
        subject_digest=factory.digest_reference("subject", raw_email),
    )
    material = {"ssn": "111-22-3333", "bureau": "v2"}
    first = factory.build(cache_class=CacheClass.TOOL, scope=scope, material=material)
    reordered = factory.build(
        cache_class=CacheClass.TOOL,
        scope=scope,
        material={"bureau": "v2", "ssn": "111-22-3333"},
    )
    rotated = other_factory.build(cache_class=CacheClass.TOOL, scope=scope, material=material)

    assert first == reordered
    assert first != rotated
    serialized = first.model_dump_json()
    assert raw_email not in serialized
    assert "111-22-3333" not in serialized


def test_key_factory_rejects_weak_secrets_and_unsupported_material() -> None:
    with pytest.raises(ValueError, match="at least 32"):
        CacheKeyFactory(b"short")
    factory = CacheKeyFactory(SECRET)
    with pytest.raises(TypeError, match="unsupported"):
        factory.build(
            cache_class=CacheClass.METADATA,
            scope=CacheScope.public("metadata"),
            material=object(),
        )
    with pytest.raises(ValueError, match="non-finite"):
        canonical_bytes(float("nan"))
