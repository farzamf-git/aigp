"""Injected and AWS-backed embedding providers for semantic caching."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

from agentic_harness.execution.cache.contracts.models import (
    CacheClass,
    CachePolicy,
    CacheScope,
    CacheStatus,
)


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Convert caller-owned text to one normalized embedding."""

    @property
    def dimensions(self) -> int: ...

    def embed(self, text: str) -> tuple[float, ...]: ...


class BedrockTitanEmbeddingProvider:
    """Lazy Amazon Titan Text Embeddings V2 adapter.

    The provider accepts an injected Bedrock Runtime client or factory so the
    reusable package never reads application configuration or credentials.
    """

    def __init__(
        self,
        *,
        model_id: str = "amazon.titan-embed-text-v2:0",
        dimensions: int = 1024,
        normalize: bool = True,
        client: Any | None = None,
        client_factory: Callable[[], Any] | None = None,
        region_name: str | None = None,
    ) -> None:
        if dimensions not in (256, 512, 1024):
            raise ValueError("Titan V2 dimensions must be 256, 512, or 1024")
        self._model_id = model_id
        self._dimensions = dimensions
        self._normalize = normalize
        self._client_instance = client
        self._client_factory = client_factory
        self._region_name = region_name
        self._lock = threading.Lock()

    @property
    def dimensions(self) -> int:
        return self._dimensions

    def embed(self, text: str) -> tuple[float, ...]:
        if not text or not text.strip():
            raise ValueError("embedding text must not be empty")
        body = json.dumps(
            {
                "inputText": text,
                "dimensions": self._dimensions,
                "normalize": self._normalize,
            },
            separators=(",", ":"),
        )
        response = self._client().invoke_model(
            modelId=self._model_id,
            contentType="application/json",
            accept="application/json",
            body=body,
        )
        raw = response["body"].read()
        payload = json.loads(raw)
        embedding = tuple(float(value) for value in payload["embedding"])
        if len(embedding) != self._dimensions:
            raise ValueError("embedding response dimensions do not match configuration")
        return embedding

    def _client(self) -> Any:
        if self._client_instance is not None:
            return self._client_instance
        with self._lock:
            if self._client_instance is None:
                if self._client_factory is not None:
                    self._client_instance = self._client_factory()
                else:
                    import boto3

                    self._client_instance = boto3.client(
                        "bedrock-runtime",
                        region_name=self._region_name,
                    )
        return self._client_instance


class CachedEmbeddingProvider:
    """Identity-scoped cache-aside decorator for an embedding provider.

    The caller supplies the exact-cache service, HMAC key factory, and a scope
    resolver. Raw text is used only as transient HMAC key material; backends,
    events, and exceptions receive only the opaque key and the embedding vector.
    Cache failures fail soft to the authoritative embedding provider by default.
    """

    def __init__(
        self,
        provider: EmbeddingProvider,
        *,
        cache: Any,
        key_factory: Any,
        scope: CacheScope | Callable[[], CacheScope | None],
        provider_ref: str,
        ttl_seconds: int = 86_400,
        operation: str = "embedding",
        fail_open: bool = True,
    ) -> None:
        if ttl_seconds < 1:
            raise ValueError("embedding cache ttl_seconds must be positive")
        if not provider_ref:
            raise ValueError("embedding provider_ref is required")
        if not operation:
            raise ValueError("embedding cache operation is required")
        self._provider = provider
        self._cache = cache
        self._key_factory = key_factory
        self._scope = scope
        self._provider_ref = provider_ref
        self._ttl_seconds = ttl_seconds
        self._operation = operation
        self._fail_open = fail_open

    @property
    def dimensions(self) -> int:
        return self._provider.dimensions

    def embed(self, text: str) -> tuple[float, ...]:
        if not text or not text.strip():
            raise ValueError("embedding text must not be empty")
        scope = self._scope() if callable(self._scope) else self._scope
        if scope is None:
            return self._validated(self._provider.embed(text))

        key = self._key_factory.build(
            cache_class=CacheClass.EMBEDDING,
            scope=scope,
            material={
                "operation": self._operation,
                "text": text,
                "provider": self._provider_ref,
                "dimensions": self.dimensions,
            },
        )
        policy = CachePolicy(
            cache_class=CacheClass.EMBEDDING,
            ttl_seconds=self._ttl_seconds,
        )
        loaded: tuple[float, ...] | None = None

        class _ProviderFailure(Exception):
            pass

        def load():
            nonlocal loaded
            try:
                loaded = self._validated(self._provider.embed(text))
            except Exception as exc:
                raise _ProviderFailure from exc
            return list(loaded)

        try:
            result = self._cache.get_or_load(
                key,
                policy,
                load,
                hit_validator=self._validate_cache_value,
                cache_loaded=self._validate_cache_value,
                metadata={"provider": self._provider_ref[:256]},
            )
            if result.outcome.status in {CacheStatus.HIT, CacheStatus.WRITE}:
                return self._validated(result.value)
        except _ProviderFailure as exc:
            if exc.__cause__ is not None:
                raise exc.__cause__
            raise
        except Exception:
            if not self._fail_open:
                raise
            if loaded is not None:
                return loaded
        return self._validated(self._provider.embed(text))

    def _validate_cache_value(self, value: Any, *_args: Any) -> bool:
        try:
            self._validated(value)
        except (TypeError, ValueError):
            return False
        return True

    def _validated(self, value: Any) -> tuple[float, ...]:
        if not isinstance(value, (list, tuple)):
            raise TypeError("embedding must be a list or tuple")
        embedding = tuple(float(item) for item in value)
        if len(embedding) != self.dimensions:
            raise ValueError("embedding dimensions do not match provider")
        if any(item != item or item in (float("inf"), float("-inf")) for item in embedding):
            raise ValueError("embedding values must be finite")
        return embedding
