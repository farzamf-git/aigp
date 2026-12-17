"""Semantic cache decisions, the OpenSearch Serverless backend, cached embeddings and cache hooks."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from agentic_harness.execution.cache import (
    AgenticObservabilityHook,
    BedrockTitanEmbeddingProvider,
    CacheClass,
    CachedEmbeddingProvider,
    CacheKeyFactory,
    CacheScope,
    CacheStatus,
    ContractValidationHook,
    ExactCache,
    InMemoryCacheBackend,
    OpenSearchServerlessSemanticBackend,
    SemanticCache,
    SemanticCacheMode,
    SemanticCandidate,
    SemanticQuery,
    decide_semantic_match,
    reference_digest,
    scope_from_identity,
    validation_chain,
)
from agentic_harness.execution.cache.models import CacheEvent, CacheOutcome
from agentic_harness_testing.aws_shapes import shaped

SECRET = b"f" * 32


def semantic_key():
    """A semantic cache key built with the test secret."""
    return CacheKeyFactory(SECRET).build(
        cache_class=CacheClass.SEMANTIC,
        scope=CacheScope.public("advisory"),
        material={"intent": "explain-fixed-rate", "prompt": "v2"},
    )


def test_semantic_decisions_enforce_mode_threshold_and_authority() -> None:
    key = semantic_key()
    candidate = SemanticCandidate(key=key, payload=b"{}", similarity=0.93)
    query = SemanticQuery(key=key, embedding=(0.1, 0.2), similarity_threshold=0.9)

    shadow = decide_semantic_match(query, candidate, mode=SemanticCacheMode.SHADOW)
    served = decide_semantic_match(query, candidate, mode=SemanticCacheMode.SERVE)
    below = decide_semantic_match(
        query,
        candidate.model_copy(update={"similarity": 0.5}),
        mode=SemanticCacheMode.SERVE,
    )
    authoritative = decide_semantic_match(
        query.model_copy(update={"authoritative": True}),
        candidate,
        mode=SemanticCacheMode.SERVE,
    )

    assert shadow.would_hit and not shadow.served and shadow.reason == "shadow-hit"
    assert served.served
    assert not below.would_hit
    assert authoritative.would_hit and not authoritative.served
    assert authoritative.reason == "authoritative-output-refused"


class _SemanticBackend:
    name = "semantic-test"

    def __init__(self) -> None:
        self.candidate = None
        self.query = None
        self.deleted = []

    def lookup(self, query):
        self.query = query
        return self.candidate

    def put(self, query, candidate):
        self.query = query
        self.candidate = candidate

    def delete(self, key):
        self.deleted.append(key)
        self.candidate = None
        return True

    def invalidate_partition(self, _key):
        self.candidate = None
        return 1

    def purge_expired(self, *, before=None):
        if self.candidate and self.candidate.is_expired(before):
            self.candidate = None
            return 1
        return 0


def test_semantic_service_persists_shadows_serves_and_validates() -> None:
    backend = _SemanticBackend()
    service = SemanticCache(backend)
    partition = semantic_key()
    exact = CacheKeyFactory(SECRET).build(
        cache_class=CacheClass.RETRIEVAL,
        scope=CacheScope.public("advisory"),
        material={"query": "fixed consumer"},
    )
    query = SemanticQuery(
        key=partition,
        embedding=(0.1, 0.2),
        similarity_threshold=0.9,
    )

    written = service.put(query, exact, ["note"], ttl_seconds=60)
    assert written.outcome.status is CacheStatus.WRITE
    backend.candidate = backend.candidate.model_copy(update={"similarity": 0.96})

    shadow = service.lookup(query, mode=SemanticCacheMode.SHADOW)
    assert shadow.value == ["note"]
    assert shadow.decision.would_hit and not shadow.decision.served

    served = service.lookup(query, mode=SemanticCacheMode.SERVE)
    assert served.value == ["note"]
    assert served.outcome.status is CacheStatus.HIT

    rejected = service.lookup(
        query,
        mode=SemanticCacheMode.SERVE,
        validator=lambda *_args: False,
    )
    assert rejected.outcome.status is CacheStatus.REJECTED


def test_opensearch_backend_uses_partition_filters_and_persistent_payload() -> None:
    calls = []
    now = datetime(2026, 9, 2, 12, 0, tzinfo=UTC)

    def request(method, path, body):
        calls.append((method, path, body))
        if method == "HEAD":
            return 200, b""
        if path.endswith("/_search"):
            source = {
                "candidate_cache_class": "retrieval",
                "candidate_namespace": "advisory",
                "candidate_digest": "b" * 64,
                "candidate_key_version": "v1",
                "payload": "WyJub3RlIl0=",
                "content_type": "application/json",
                "metadata_json": '{"operation":"retrieval"}',
                "created_at": int(now.timestamp()),
                "expires_at": int((now + timedelta(minutes=5)).timestamp()),
            }
            # score=1 means cosine similarity=1 and normalized similarity=1.
            return 200, json.dumps(
                {"hits": {"hits": [{"_score": 1.0, "_source": source}]}}
            ).encode()
        if path.startswith("/_bulk"):
            return 200, json.dumps(
                {
                    "errors": False,
                    "items": [{"index": {"status": 201, "_id": "generated-id"}}],
                }
            ).encode()
        return 201, b"{}"

    backend = OpenSearchServerlessSemanticBackend(
        "collection.us-east-1.aoss.amazonaws.com",
        "semantic-cache",
        region_name="us-east-1",
        dimensions=2,
        request=request,
        clock=lambda: now,
        refresh_on_write=True,
    )
    query = SemanticQuery(
        key=semantic_key(),
        embedding=(0.1, 0.2),
        similarity_threshold=0.9,
    )
    candidate = backend.lookup(query)

    assert candidate is not None
    assert candidate.payload == b'["note"]'
    assert candidate.metadata == {"operation": "retrieval"}
    search = calls[-1][2]
    filters = search["query"]["knn"]["embedding"]["filter"]["bool"]["filter"]
    assert {"term": {"partition_digest": query.key.digest}} in filters
    assert {"range": {"expires_at": {"gt": int(now.timestamp())}}} in filters

    backend.put(query, candidate)
    assert calls[-1][1] == "/_bulk"
    action, stored_payload, trailing = calls[-1][2].split(b"\n")
    assert trailing == b""
    assert json.loads(action)["index"]["_index"] == "semantic-cache"
    assert "_id" not in json.loads(action)["index"]
    stored = json.loads(stored_payload)
    assert stored["partition_digest"] == query.key.digest
    assert stored["payload"] == "WyJub3RlIl0="
    assert stored["metadata_json"] == '{"operation":"retrieval"}'


def test_opensearch_backend_lazily_creates_private_index_once() -> None:
    calls = []
    exists = False

    def request(method, path, body):
        nonlocal exists
        calls.append((method, path, body))
        if method == "HEAD":
            return (200 if exists else 404), b""
        if method == "PUT":
            exists = True
            return 201, b"{}"
        raise AssertionError(f"unexpected request: {method} {path}")

    backend = OpenSearchServerlessSemanticBackend(
        "collection.us-east-1.aoss.amazonaws.com",
        "semantic-cache",
        region_name="us-east-1",
        dimensions=256,
        request=request,
    )

    backend.ensure_index()
    backend.ensure_index()

    assert [(method, path) for method, path, _ in calls] == [
        ("HEAD", "/semantic-cache"),
        ("PUT", "/semantic-cache"),
    ]
    assert calls[1][2] == backend.index_mapping(256)


def test_opensearch_backend_requires_generated_bulk_document_id() -> None:
    now = datetime(2026, 9, 2, 12, 0, tzinfo=UTC)

    def request(method, path, _body):
        if method == "HEAD":
            return 200, b""
        if path.startswith("/_bulk"):
            return 200, json.dumps(
                {"errors": False, "items": [{"index": {"status": 201}}]}
            ).encode()
        raise AssertionError(f"unexpected request: {method} {path}")

    backend = OpenSearchServerlessSemanticBackend(
        "collection.us-east-1.aoss.amazonaws.com",
        "semantic-cache",
        region_name="us-east-1",
        dimensions=2,
        request=request,
    )
    query = SemanticQuery(
        key=semantic_key(),
        embedding=(0.1, 0.2),
        similarity_threshold=0.9,
    )
    candidate = SemanticCandidate(
        key=semantic_key(),
        payload=b"{}",
        similarity=1.0,
        created_at=now,
        expires_at=now + timedelta(minutes=5),
    )

    with pytest.raises(RuntimeError, match="semantic write"):
        backend.put(query, candidate)


def test_opensearch_backend_rejects_generated_id_over_serverless_byte_limit() -> None:
    now = datetime(2026, 9, 2, 12, 0, tzinfo=UTC)

    def request(method, path, _body):
        if method == "HEAD":
            return 200, b""
        if path == "/_bulk":
            return 200, json.dumps(
                {
                    "errors": False,
                    "items": [{"index": {"status": 201, "_id": "é" * 257}}],
                }
            ).encode()
        raise AssertionError(f"unexpected request: {method} {path}")

    backend = OpenSearchServerlessSemanticBackend(
        "collection.us-east-1.aoss.amazonaws.com",
        "semantic-cache",
        region_name="us-east-1",
        dimensions=2,
        request=request,
    )
    query = SemanticQuery(
        key=semantic_key(),
        embedding=(0.1, 0.2),
        similarity_threshold=0.9,
    )
    candidate = SemanticCandidate(
        key=semantic_key(),
        payload=b"{}",
        similarity=1.0,
        created_at=now,
        expires_at=now + timedelta(minutes=5),
    )

    with pytest.raises(RuntimeError, match="semantic write"):
        backend.put(query, candidate)


def test_opensearch_backend_rejects_malformed_generated_id() -> None:
    assert OpenSearchServerlessSemanticBackend._valid_document_id("\ud800") is False


def test_opensearch_backend_uses_bounded_search_then_bulk_delete() -> None:
    calls = []

    def request(method, path, body):
        calls.append((method, path, body))
        if method == "HEAD":
            return 200, b""
        if path.endswith("/_search"):
            return 200, json.dumps(
                {
                    "hits": {
                        "total": {"value": 3, "relation": "eq"},
                        "hits": [{"_id": "one"}, {"_id": "two"}, {"_id": "three"}],
                    }
                }
            ).encode()
        if path == "/_bulk":
            actions = [json.loads(line) for line in body.decode("utf-8").splitlines() if line]
            return 200, json.dumps(
                {
                    "errors": False,
                    "items": [{"delete": {"status": 200}} for _action in actions],
                }
            ).encode()
        raise AssertionError(f"unexpected request: {method} {path}")

    backend = OpenSearchServerlessSemanticBackend(
        "collection.us-east-1.aoss.amazonaws.com",
        "semantic-cache",
        region_name="us-east-1",
        dimensions=2,
        request=request,
        delete_search_limit=3,
        delete_batch_size=2,
    )

    assert backend.invalidate_partition(semantic_key()) == 3

    search = next(call for call in calls if call[1].endswith("/_search"))
    assert search[2]["size"] == 3
    assert search[2]["track_total_hits"] is True
    assert search[2]["_source"] is False
    bulk_calls = [call for call in calls if call[1] == "/_bulk"]
    assert len(bulk_calls) == 2
    actions = [
        json.loads(line)
        for _method, _path, payload in bulk_calls
        for line in payload.decode("utf-8").splitlines()
        if line
    ]
    assert [action["delete"]["_id"] for action in actions] == ["one", "two", "three"]
    assert all(action["delete"]["_index"] == "semantic-cache" for action in actions)
    assert all("_delete_by_query" not in path for _method, path, _body in calls)


def test_opensearch_backend_refuses_unbounded_delete_result() -> None:
    calls = []

    def request(method, path, body):
        calls.append((method, path, body))
        if method == "HEAD":
            return 200, b""
        return 200, json.dumps(
            {
                "hits": {
                    "total": {"value": 3, "relation": "eq"},
                    "hits": [{"_id": "one"}, {"_id": "two"}],
                }
            }
        ).encode()

    backend = OpenSearchServerlessSemanticBackend(
        "collection.us-east-1.aoss.amazonaws.com",
        "semantic-cache",
        region_name="us-east-1",
        request=request,
        delete_search_limit=2,
        delete_batch_size=1,
    )

    with pytest.raises(RuntimeError, match="exceeded bounded delete limit 2"):
        backend.purge_expired()
    assert all(path != "/_bulk" for _method, path, _body in calls)


def test_opensearch_backend_retries_only_classified_policy_propagation() -> None:
    attempts = 0
    sleeps = []

    def request(_method, _path, _body):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return (
                403,
                b'{"error":{"type":"security_exception","reason":"secret"}}',
                {"x-aoss-response-hint": "X01:gw-helper-deny"},
            )
        return 200, b""

    backend = OpenSearchServerlessSemanticBackend(
        "collection.us-east-1.aoss.amazonaws.com",
        "semantic-cache",
        region_name="us-east-1",
        request=request,
        policy_propagation_attempts=4,
        policy_propagation_base_seconds=0.1,
        sleep=sleeps.append,
    )

    backend.ensure_index()

    assert attempts == 3
    assert sleeps == [0.1, 0.2]


def test_opensearch_backend_does_not_retry_unclassified_denial_or_leak_reason() -> None:
    attempts = 0

    def request(_method, _path, _body):
        nonlocal attempts
        attempts += 1
        return (
            403,
            b'{"error":{"type":"security_exception","reason":"arn:secret"}}',
            {"x-aoss-response-hint": "untrusted-provider-hint"},
        )

    backend = OpenSearchServerlessSemanticBackend(
        "collection.us-east-1.aoss.amazonaws.com",
        "semantic-cache",
        region_name="us-east-1",
        request=request,
        sleep=lambda _seconds: pytest.fail("unclassified denial must not retry"),
    )

    with pytest.raises(RuntimeError) as raised:
        backend.ensure_index()

    assert attempts == 1
    assert "code security_exception" in str(raised.value)
    assert "untrusted-provider-hint" not in str(raised.value)
    assert "arn:secret" not in str(raised.value)


def test_opensearch_backend_does_not_retry_network_policy_denial() -> None:
    attempts = 0

    def request(_method, _path, _body):
        nonlocal attempts
        attempts += 1
        return (
            401,
            b'{"error":{"type":"security_exception"}}',
            {"x-aoss-response-hint": "X01:network-policy-deny"},
        )

    backend = OpenSearchServerlessSemanticBackend(
        "collection.us-east-1.aoss.amazonaws.com",
        "semantic-cache",
        region_name="us-east-1",
        request=request,
        sleep=lambda _seconds: pytest.fail("network denial must not retry"),
    )

    with pytest.raises(RuntimeError) as raised:
        backend.ensure_index()

    assert attempts == 1
    assert "hint X01:network-policy-deny" in str(raised.value)


def test_opensearch_backend_does_not_retry_non_policy_error_with_gateway_hint() -> None:
    attempts = 0

    def request(_method, _path, _body):
        nonlocal attempts
        attempts += 1
        return (
            403,
            b'{"error":{"type":"illegal_argument_exception"}}',
            {"x-aoss-response-hint": "X01:gw-helper-deny"},
        )

    backend = OpenSearchServerlessSemanticBackend(
        "collection.us-east-1.aoss.amazonaws.com",
        "semantic-cache",
        region_name="us-east-1",
        request=request,
        sleep=lambda _seconds: pytest.fail("non-policy errors must not retry"),
    )

    with pytest.raises(RuntimeError) as raised:
        backend.ensure_index()

    assert attempts == 1
    assert "hint X01:gw-helper-deny" in str(raised.value)
    assert "code illegal_argument_exception" in str(raised.value)


def test_opensearch_backend_signs_required_serverless_payload_hash(monkeypatch) -> None:
    from botocore.credentials import Credentials

    captured = {}

    class Session:
        @staticmethod
        def get_credentials():
            return Credentials("access", "secret", "session")

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        @staticmethod
        def read():
            return b"{}"

    def urlopen(request, *, timeout):
        captured["headers"] = dict(request.header_items())
        captured["data"] = request.data
        captured["timeout"] = timeout
        return Response()

    monkeypatch.setattr("agentic_harness.execution.cache.opensearch.urlopen", urlopen)
    backend = OpenSearchServerlessSemanticBackend(
        "collection.us-east-1.aoss.amazonaws.com",
        "semantic-cache",
        region_name="us-east-1",
        dimensions=2,
        session=Session(),
    )

    status, _ = backend._request("POST", "/_search", {"query": {"match_all": {}}})

    assert status == 200
    assert (
        captured["headers"]["X-amz-content-sha256"] == hashlib.sha256(captured["data"]).hexdigest()
    )
    assert "x-amz-content-sha256" in captured["headers"]["Authorization"]
    assert captured["timeout"] == 5.0


def test_titan_embedding_provider_is_lazy_and_validates_dimensions() -> None:
    calls = []
    embedding = [0.1] * 256

    @shaped("bedrock-runtime")
    class Client:
        def invoke_model(self, **kwargs):
            calls.append(kwargs)
            return {"body": BytesIO(json.dumps({"embedding": embedding}).encode())}

    provider = BedrockTitanEmbeddingProvider(
        dimensions=256,
        client=Client(),
    )
    assert provider.embed("safe query") == tuple(embedding)
    assert json.loads(calls[0]["body"])["normalize"] is True


def test_cached_embedding_provider_reuses_identity_safe_exact_entry() -> None:
    class Provider:
        dimensions = 2

        def __init__(self) -> None:
            self.calls = 0

        def embed(self, text: str):
            self.calls += 1
            return (float(len(text)), 1.0)

    provider = Provider()
    cached = CachedEmbeddingProvider(
        provider,
        cache=ExactCache(InMemoryCacheBackend()),
        key_factory=CacheKeyFactory(SECRET),
        scope=CacheScope.public("routing-artifacts"),
        provider_ref="titan-v2",
        operation="semantic-routing-exemplar",
    )

    first = cached.embed("approved synthetic example")
    second = cached.embed("approved synthetic example")

    assert first == second
    assert provider.calls == 1


def test_cached_embedding_provider_fails_soft_when_cache_is_unavailable() -> None:
    class Provider:
        dimensions = 2

        def embed(self, _text: str):
            return (0.2, 0.8)

    class FailedCache:
        def get(self, *_args, **_kwargs):
            raise RuntimeError("cache unavailable")

        def put(self, *_args, **_kwargs):
            raise RuntimeError("cache unavailable")

    cached = CachedEmbeddingProvider(
        Provider(),
        cache=FailedCache(),
        key_factory=CacheKeyFactory(SECRET),
        scope=CacheScope.public("routing-artifacts"),
        provider_ref="titan-v2",
    )

    assert cached.embed("route this request") == (0.2, 0.8)


def test_identity_scope_hashes_every_reference_without_importing_identity() -> None:
    factory = CacheKeyFactory(SECRET)
    identity = SimpleNamespace(
        principal=SimpleNamespace(tenant_id="tenant-secret", subject_key="borrower@example.com"),
        agent=SimpleNamespace(agent_id="underwriter/v3"),
        job=SimpleNamespace(job_id="application-123", authority_id="auth-9", authority_version=2),
    )
    scope = scope_from_identity(identity, factory, namespace="consumer-tools")
    serialized = scope.model_dump_json()
    for raw in (
        "tenant-secret",
        "borrower@example.com",
        "underwriter/v3",
        "application-123",
        "auth-9",
    ):
        assert raw not in serialized
    assert scope.tenant_digest and scope.subject_digest and scope.authority_digest


def test_identity_scope_refuses_implicit_public_scope() -> None:
    factory = CacheKeyFactory(SECRET)
    empty = SimpleNamespace(principal=None, agent=None, job=None)
    try:
        scope_from_identity(empty, factory, namespace="empty")
    except ValueError as error:
        assert "no cache-scoping references" in str(error)
    else:
        raise AssertionError("empty identity must not become public implicitly")
    assert scope_from_identity(
        empty,
        factory,
        namespace="public-reference",
        allow_shared=True,
    ).shared


def test_prompt_and_contract_references_are_hmac_digested() -> None:
    factory = CacheKeyFactory(SECRET)
    prompt = SimpleNamespace(
        ref="underwriter/v3@abcdef123456",
        text="raw prompt must never be inspected",
    )
    digest = reference_digest(prompt, factory, kind="prompt")
    assert len(digest) == 64
    assert "underwriter" not in digest


class Contract(BaseModel):
    """Response contract the validation hook checks."""

    approved: bool


def test_contract_hook_and_validation_chain() -> None:
    hook = ContractValidationHook(Contract)
    key = semantic_key()
    assert hook({"approved": True}, key, None)
    assert not hook({"approved": "not-a-bool"}, key, None)
    combined = validation_chain(hook, lambda value, _key, _entry: value["approved"])
    assert combined({"approved": True}, key, None)
    assert not combined({"approved": False}, key, None)


class FakeInstrumentation:
    """Records events, counters and histograms the observability hook emits."""

    def __init__(self) -> None:
        self.events = []
        self.counters = []
        self.histograms = []

    def event(self, name, *, attributes):
        """Record one event."""
        self.events.append((name, attributes))

    def counter(self, name, value=1, *, attributes):
        """Record one counter increment."""
        self.counters.append((name, value, attributes))

    def histogram(self, name, value, *, attributes):
        """Record one histogram value."""
        self.histograms.append((name, value, attributes))


def test_observability_adapter_emits_only_bounded_safe_dimensions() -> None:
    instrumentation = FakeInstrumentation()
    hook = AgenticObservabilityHook(instrumentation)
    hook(
        CacheEvent(
            operation="cache.hit",
            outcome=CacheOutcome(
                status=CacheStatus.HIT,
                cache_class=CacheClass.TOOL,
                backend="dynamodb",
                reason="validated-hit",
                key_digest="a" * 12,
                latency_ms=2.4,
            ),
        )
    )
    attributes = instrumentation.events[0][1]
    assert attributes == {
        "cache.class": "tool",
        "cache.status": "hit",
        "cache.backend": "dynamodb",
        "cache.reason": "validated-hit",
        "cache.coalesced": False,
    }
    assert "cache.key_digest" not in attributes
    assert instrumentation.counters[0][0] == "agentic.cache.operations"
    assert instrumentation.histograms[0][0] == "agentic.cache.latency"
