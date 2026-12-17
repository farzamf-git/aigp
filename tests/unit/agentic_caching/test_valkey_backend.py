from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from agentic_harness.execution.cache import (
    CacheClass,
    CacheKeyFactory,
    CacheScope,
    SemanticCandidate,
    SemanticQuery,
    ValkeyConnectionSettings,
    ValkeySemanticCacheBackend,
)

SECRET = b"v" * 32


def _key(*, cache_class: CacheClass, material: str):
    return CacheKeyFactory(SECRET).build(
        cache_class=cache_class,
        scope=CacheScope.public("semantic"),
        material={"value": material},
    )


class FakeValkey:
    def __init__(self) -> None:
        self.documents: dict[str, dict[str, object]] = {}
        self.commands: list[tuple[object, ...]] = []
        self.index_created = False

    def execute_command(self, *args):
        self.commands.append(args)
        command = args[0]
        if command == "FT.CREATE":
            self.index_created = True
            return b"OK"
        if command == "HSET":
            self.documents[str(args[1])] = dict(zip(args[2::2], args[3::2], strict=True))
            return len(args[2::2])
        if command == "EXPIREAT":
            return 1
        if command == "DEL":
            removed = 0
            for key in args[1:]:
                if self.documents.pop(str(key), None) is not None:
                    removed += 1
            return removed
        if command == "FT.SEARCH":
            query = str(args[2])
            matches = [
                (document_id, fields)
                for document_id, fields in self.documents.items()
                if self._matches(query, fields)
            ]
            if "NOCONTENT" in args:
                return [len(matches), *(document_id.encode() for document_id, _ in matches)]
            if not matches:
                return [0]
            document_id, fields = matches[0]
            returned = []
            for field in args[args.index("RETURN") + 2 : args.index("LIMIT")]:
                returned.extend((field, fields.get(field, b"0")))
            # The stored vector is an exact match for this focused adapter test.
            position = returned.index("__embedding_score") + 1
            returned[position] = b"0"
            return [1, document_id.encode(), returned]
        raise AssertionError(f"unexpected command: {command}")

    @staticmethod
    def _matches(query: str, fields: dict[str, object]) -> bool:
        if "@candidate_storage_key" in query:
            return str(fields["candidate_storage_key"]).replace(":", "\\:") in query
        if "@partition_digest" in query:
            return str(fields["partition_digest"]) in query
        if "@expires_at:[-inf" in query:
            cutoff = int(query.rsplit(" ", 1)[-1].rstrip("]"))
            return int(fields["expires_at"]) <= cutoff
        return True


class ExistingIndexValkey(FakeValkey):
    def execute_command(self, *args):
        if args[0] == "FT.CREATE":
            raise RuntimeError("Index idx:agentic-cache in database 0 already exists.")
        return super().execute_command(*args)


def test_valkey_round_trip_partition_delete_and_ttl_commands() -> None:
    now = datetime(2026, 9, 21, 12, 0, tzinfo=UTC)
    client = FakeValkey()
    backend = ValkeySemanticCacheBackend(
        dimensions=2,
        client=client,
        clock=lambda: now,
    )
    partition = _key(cache_class=CacheClass.SEMANTIC, material="partition")
    candidate_key = _key(cache_class=CacheClass.RETRIEVAL, material="candidate")
    query = SemanticQuery(
        key=partition,
        embedding=(1.0, 0.0),
        similarity_threshold=0.9,
    )
    candidate = SemanticCandidate(
        key=candidate_key,
        payload=b'{"answer":"cached"}',
        similarity=1.0,
        created_at=now,
        expires_at=now + timedelta(minutes=5),
        metadata={"contract": "opaque-v1"},
    )

    backend.put(query, candidate)
    result = backend.lookup(query)

    assert result is not None
    assert result.key == candidate_key
    assert result.payload == candidate.payload
    assert result.similarity == 1.0
    assert client.index_created
    assert any(command[0] == "EXPIREAT" for command in client.commands)
    search = next(command for command in client.commands if command[0] == "FT.SEARCH")
    assert "SORTBY" not in search
    assert " AS " not in str(search[2])
    assert "__embedding_score" in search
    assert backend.invalidate_partition(partition) == 1
    assert backend.lookup(query) is None


def test_valkey_tolerates_provider_existing_index_message() -> None:
    backend = ValkeySemanticCacheBackend(dimensions=2, client=ExistingIndexValkey())

    backend.ensure_index()
    backend.ensure_index()


def test_valkey_delete_and_bounded_expiry_cleanup() -> None:
    now = datetime(2026, 9, 21, 12, 0, tzinfo=UTC)
    client = FakeValkey()
    backend = ValkeySemanticCacheBackend(dimensions=2, client=client, clock=lambda: now)
    partition = _key(cache_class=CacheClass.SEMANTIC, material="partition")
    candidate_key = _key(cache_class=CacheClass.RETRIEVAL, material="candidate")
    query = SemanticQuery(
        key=partition,
        embedding=(1.0, 0.0),
        similarity_threshold=0.9,
    )

    def store(expires_at: datetime) -> None:
        backend.put(
            query,
            SemanticCandidate(
                key=candidate_key,
                payload=b"{}",
                similarity=1.0,
                created_at=now,
                expires_at=expires_at,
            ),
        )

    store(now + timedelta(minutes=5))
    assert backend.delete(candidate_key) is True
    assert backend.delete(candidate_key) is False

    store(now + timedelta(minutes=5))
    assert backend.purge_expired(before=now + timedelta(minutes=10)) == 1


def test_valkey_connection_is_tls_iam_ready_and_contains_no_token() -> None:
    settings = ValkeyConnectionSettings(
        host="cache.example.local",
        username="agentic-cache-runtime",
    )
    kwargs = settings.client_kwargs()
    assert kwargs["ssl"] is True
    assert kwargs["decode_responses"] is False
    assert "password" not in kwargs
    assert "token" not in kwargs

    with pytest.raises(ValidationError, match="requires TLS"):
        ValkeyConnectionSettings(
            host="cache.example.local",
            username="agentic-cache-runtime",
            tls=False,
        )

    with pytest.raises(ValidationError, match="user name"):
        ValkeyConnectionSettings(host="cache.example.local")


def test_valkey_rejects_dimension_mismatch_without_sending_vector() -> None:
    client = FakeValkey()
    backend = ValkeySemanticCacheBackend(dimensions=3, client=client)
    query = SemanticQuery(
        key=_key(cache_class=CacheClass.SEMANTIC, material="partition"),
        embedding=(1.0, 0.0),
        similarity_threshold=0.9,
    )
    with pytest.raises(ValueError, match="dimensions"):
        backend.lookup(query)
    assert all(command[0] != "FT.SEARCH" for command in client.commands)
