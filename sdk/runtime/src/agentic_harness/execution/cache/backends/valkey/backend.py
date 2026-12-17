"""Injected-client Valkey vector cache with partition-first filtering."""

from __future__ import annotations

import hashlib
import json
import struct
import threading
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Protocol, runtime_checkable

from pydantic import Field, model_validator

from agentic_harness.execution.cache.contracts.models import (
    CacheClass,
    CacheKey,
    ImmutableModel,
    utc_now,
)
from agentic_harness.execution.cache.semantic.service import SemanticCandidate, SemanticQuery


@runtime_checkable
class _ValkeyClient(Protocol):
    def execute_command(self, *args: Any) -> Any: ...


class ValkeyConnectionSettings(ImmutableModel):
    """Connection metadata suitable for a caller-owned Valkey client factory.

    Authentication tokens are intentionally absent. For ElastiCache IAM
    authentication, the host injects a redis-py credential provider that mints
    and refreshes SigV4 tokens.
    """

    host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=6379, ge=1, le=65_535)
    tls: bool = True
    iam_auth: bool = True
    username: str | None = Field(default=None, min_length=1, max_length=128)
    database: int = Field(default=0, ge=0)
    socket_timeout_seconds: float = Field(default=2.0, gt=0, le=60)

    @model_validator(mode="after")
    def _iam_requires_tls_and_user(self) -> ValkeyConnectionSettings:
        if (
            "://" in self.host
            or "@" in self.host
            or any(character.isspace() for character in self.host)
        ):
            raise ValueError("Valkey host must be a bare endpoint without credentials")
        if self.iam_auth and not self.tls:
            raise ValueError("Valkey IAM authentication requires TLS")
        if self.iam_auth and self.username is None:
            raise ValueError("Valkey IAM authentication requires a user name")
        return self

    def client_kwargs(self) -> dict[str, Any]:
        """Return non-secret redis-py connection arguments."""
        return {
            "host": self.host,
            "port": self.port,
            "ssl": self.tls,
            "username": self.username,
            "db": self.database,
            "socket_timeout": self.socket_timeout_seconds,
            "decode_responses": False,
        }


class ValkeySemanticCacheBackend:
    """Low-latency semantic cache over Valkey vector search.

    The adapter owns cache documents only. It does not create clusters, mint
    IAM tokens, open network paths, or log commands. All searchable partition
    values and document identifiers are opaque cache digests.
    """

    name = "valkey-semantic"

    def __init__(
        self,
        *,
        dimensions: int,
        client: _ValkeyClient | None = None,
        client_factory: Callable[[ValkeyConnectionSettings], _ValkeyClient] | None = None,
        connection: ValkeyConnectionSettings | None = None,
        index_name: str = "idx:agentic-semantic-cache",
        key_prefix: str = "agentic-cache:semantic:",
        clock: Callable[[], datetime] = utc_now,
        delete_search_limit: int = 1_000,
    ) -> None:
        if dimensions < 1 or dimensions > 8_192:
            raise ValueError("Valkey vector dimensions must be between 1 and 8192")
        if not index_name or not key_prefix:
            raise ValueError("Valkey index_name and key_prefix are required")
        if delete_search_limit < 1:
            raise ValueError("delete_search_limit must be positive")
        if client is None and client_factory is None:
            raise ValueError("an injected Valkey client or client_factory is required")
        if client is None and connection is None:
            raise ValueError("Valkey connection settings are required with client_factory")
        self._dimensions = dimensions
        self._client_instance = client
        self._client_factory = client_factory
        self._connection = connection
        self._index_name = index_name
        self._key_prefix = key_prefix
        self._clock = clock
        self._delete_search_limit = delete_search_limit
        self._client_lock = threading.Lock()
        self._index_lock = threading.Lock()
        self._index_ready = False

    @property
    def dimensions(self) -> int:
        return self._dimensions

    @property
    def connection_settings(self) -> ValkeyConnectionSettings | None:
        return self._connection

    def ensure_index(self) -> None:
        """Create the HASH/HNSW index once, tolerating a concurrent creator."""
        if self._index_ready:
            return
        with self._index_lock:
            if self._index_ready:
                return
            try:
                self._execute(
                    "FT.CREATE",
                    self._index_name,
                    "ON",
                    "HASH",
                    "PREFIX",
                    1,
                    self._key_prefix,
                    "SCHEMA",
                    "partition_digest",
                    "TAG",
                    "namespace",
                    "TAG",
                    "cache_class",
                    "TAG",
                    "candidate_storage_key",
                    "TAG",
                    "expires_at",
                    "NUMERIC",
                    "SORTABLE",
                    "embedding",
                    "VECTOR",
                    "HNSW",
                    6,
                    "TYPE",
                    "FLOAT32",
                    "DIM",
                    self._dimensions,
                    "DISTANCE_METRIC",
                    "COSINE",
                )
            except Exception as error:
                if not self._index_exists_error(error):
                    raise RuntimeError("Valkey semantic index creation failed") from error
            self._index_ready = True

    def lookup(self, query: SemanticQuery) -> SemanticCandidate | None:
        self.ensure_index()
        self._validate_embedding(query.embedding)
        now_epoch = int(self._clock().timestamp())
        filter_query = (
            f"(@partition_digest:{{{self._tag(query.key.digest)}}} "
            f"@namespace:{{{self._tag(query.key.namespace)}}} "
            f"@cache_class:{{{self._tag(query.key.cache_class.value)}}} "
            f"@expires_at:[({now_epoch} +inf])"
            f"=>[KNN {query.top_k} @embedding $vector]"
        )
        response = self._execute(
            "FT.SEARCH",
            self._index_name,
            filter_query,
            "PARAMS",
            2,
            "vector",
            self._vector_blob(query.embedding),
            "RETURN",
            10,
            "candidate_cache_class",
            "candidate_namespace",
            "candidate_digest",
            "candidate_key_version",
            "payload",
            "content_type",
            "metadata_json",
            "created_at",
            "expires_at",
            "__embedding_score",
            "LIMIT",
            0,
            query.top_k,
            "DIALECT",
            2,
        )
        documents = self._search_documents(response)
        if not documents:
            return None
        fields = documents[0][1]
        distance = float(self._text(fields["__embedding_score"]))
        cosine_similarity = 1.0 - distance
        normalized = max(0.0, min(1.0, (cosine_similarity + 1.0) / 2.0))
        key = CacheKey(
            cache_class=CacheClass(self._text(fields["candidate_cache_class"])),
            namespace=self._text(fields["candidate_namespace"]),
            digest=self._text(fields["candidate_digest"]),
            key_version=self._text(fields["candidate_key_version"]),
        )
        return SemanticCandidate(
            key=key,
            payload=self._bytes(fields["payload"]),
            similarity=normalized,
            created_at=datetime.fromtimestamp(int(self._text(fields["created_at"])), tz=UTC),
            expires_at=datetime.fromtimestamp(int(self._text(fields["expires_at"])), tz=UTC),
            content_type=self._text(fields["content_type"]),
            metadata=json.loads(self._text(fields.get("metadata_json", b"{}"))),
        )

    def put(self, query: SemanticQuery, candidate: SemanticCandidate) -> None:
        self.ensure_index()
        self._validate_embedding(query.embedding)
        if candidate.is_expired(self._clock()):
            return
        document_key = self._document_key(query.key, candidate.key)
        fields: tuple[Any, ...] = (
            "partition_digest",
            query.key.digest,
            "namespace",
            query.key.namespace,
            "cache_class",
            query.key.cache_class.value,
            "candidate_storage_key",
            candidate.key.storage_key,
            "candidate_cache_class",
            candidate.key.cache_class.value,
            "candidate_namespace",
            candidate.key.namespace,
            "candidate_digest",
            candidate.key.digest,
            "candidate_key_version",
            candidate.key.key_version,
            "payload",
            candidate.payload,
            "content_type",
            candidate.content_type,
            "metadata_json",
            json.dumps(dict(candidate.metadata), separators=(",", ":"), sort_keys=True),
            "created_at",
            int(candidate.created_at.timestamp()),
            "expires_at",
            int(candidate.expires_at.timestamp()),
            "embedding",
            self._vector_blob(query.embedding),
        )
        client = self._client()
        pipeline_factory = getattr(client, "pipeline", None)
        if callable(pipeline_factory):
            pipeline = pipeline_factory(transaction=True)
            pipeline.execute_command("HSET", document_key, *fields)
            pipeline.execute_command(
                "EXPIREAT", document_key, int(candidate.expires_at.timestamp())
            )
            pipeline.execute()
            return
        self._execute("HSET", document_key, *fields)
        self._execute("EXPIREAT", document_key, int(candidate.expires_at.timestamp()))

    def delete(self, key: CacheKey) -> bool:
        self.ensure_index()
        documents = self._document_ids(f"@candidate_storage_key:{{{self._tag(key.storage_key)}}}")
        return self._delete_documents(documents) > 0

    def invalidate_partition(self, key: CacheKey) -> int:
        self.ensure_index()
        documents = self._document_ids(
            f"@partition_digest:{{{self._tag(key.digest)}}} "
            f"@namespace:{{{self._tag(key.namespace)}}} "
            f"@cache_class:{{{self._tag(key.cache_class.value)}}}"
        )
        return self._delete_documents(documents)

    def purge_expired(self, *, before: datetime | None = None) -> int:
        """Delete expired indexed hashes; ordinary expiry is already enforced by Valkey."""
        self.ensure_index()
        cutoff = int((before or self._clock()).timestamp())
        documents = self._document_ids(f"@expires_at:[-inf {cutoff}]")
        return self._delete_documents(documents)

    def _document_ids(self, query: str) -> tuple[str, ...]:
        response = self._execute(
            "FT.SEARCH",
            self._index_name,
            query,
            "NOCONTENT",
            "LIMIT",
            0,
            self._delete_search_limit + 1,
            "DIALECT",
            2,
        )
        documents = self._search_documents(response, no_content=True)
        if len(documents) > self._delete_search_limit:
            raise RuntimeError("Valkey cache cleanup exceeded its bounded delete limit")
        return tuple(document_id for document_id, _fields in documents)

    def _delete_documents(self, document_ids: Sequence[str]) -> int:
        if not document_ids:
            return 0
        result = self._execute("DEL", *document_ids)
        return int(result or 0)

    def _execute(self, *args: Any) -> Any:
        return self._client().execute_command(*args)

    def _client(self) -> _ValkeyClient:
        if self._client_instance is not None:
            return self._client_instance
        with self._client_lock:
            if self._client_instance is None:
                assert self._client_factory is not None
                assert self._connection is not None
                self._client_instance = self._client_factory(self._connection)
        return self._client_instance

    def _validate_embedding(self, embedding: tuple[float, ...]) -> None:
        if len(embedding) != self._dimensions:
            raise ValueError("semantic embedding dimensions do not match Valkey index")
        if any(value != value or value in (float("inf"), float("-inf")) for value in embedding):
            raise ValueError("semantic embeddings must contain finite values")

    @staticmethod
    def _vector_blob(embedding: tuple[float, ...]) -> bytes:
        return struct.pack(f"<{len(embedding)}f", *embedding)

    def _document_key(self, partition: CacheKey, candidate: CacheKey) -> str:
        digest = hashlib.sha256(
            f"{partition.storage_key}\x00{candidate.storage_key}".encode()
        ).hexdigest()
        return f"{self._key_prefix}{digest}"

    @staticmethod
    def _tag(value: str) -> str:
        special = set(r""",.<>{}[]\"':;!@#$%^&*()-+=~|/ """)
        return "".join(
            f"\\{character}" if character in special else character for character in value
        )

    @staticmethod
    def _index_exists_error(error: Exception) -> bool:
        message = str(error).lower()
        return "index" in message and "already exists" in message

    @classmethod
    def _search_documents(
        cls,
        response: Any,
        *,
        no_content: bool = False,
    ) -> tuple[tuple[str, dict[str, Any]], ...]:
        if isinstance(response, Mapping):
            raw_results = response.get("results", ())
            return tuple(
                (
                    cls._text(item.get("id")),
                    {
                        cls._text(key): value
                        for key, value in (item.get("extra_attributes") or {}).items()
                    },
                )
                for item in raw_results
                if isinstance(item, Mapping) and item.get("id") is not None
            )
        if not isinstance(response, Sequence) or isinstance(response, (str, bytes, bytearray)):
            raise RuntimeError("Valkey search returned an unsupported response")
        items = list(response)[1:]
        documents: list[tuple[str, dict[str, Any]]] = []
        stride = 1 if no_content else 2
        if len(items) % stride:
            raise RuntimeError("Valkey search returned a malformed response")
        for index in range(0, len(items), stride):
            document_id = cls._text(items[index])
            if no_content:
                documents.append((document_id, {}))
                continue
            raw_fields = items[index + 1]
            if not isinstance(raw_fields, Sequence) or isinstance(
                raw_fields, (str, bytes, bytearray)
            ):
                raise RuntimeError("Valkey search returned malformed document fields")
            field_items = list(raw_fields)
            if len(field_items) % 2:
                raise RuntimeError("Valkey search returned unpaired document fields")
            documents.append(
                (
                    document_id,
                    {
                        cls._text(field_items[position]): field_items[position + 1]
                        for position in range(0, len(field_items), 2)
                    },
                )
            )
        return tuple(documents)

    @staticmethod
    def _text(value: Any) -> str:
        if isinstance(value, bytes):
            return value.decode("utf-8")
        if isinstance(value, str):
            return value
        return str(value)

    @staticmethod
    def _bytes(value: Any) -> bytes:
        if isinstance(value, bytes):
            return value
        if isinstance(value, bytearray):
            return bytes(value)
        if isinstance(value, str):
            return value.encode()
        raise RuntimeError("Valkey cache payload is not binary")
