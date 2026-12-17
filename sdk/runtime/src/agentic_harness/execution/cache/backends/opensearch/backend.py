"""AWS SigV4 OpenSearch Serverless semantic-cache backend."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from agentic_harness.execution.cache.contracts.models import CacheClass, CacheKey, utc_now
from agentic_harness.execution.cache.semantic.service import SemanticCandidate, SemanticQuery

_ALLOWED_AOSS_RESPONSE_HINTS = frozenset(
    {
        "X01:gw-helper-deny",
        "X01:network-policy-deny",
    }
)
_ALLOWED_AOSS_ERROR_CODES = frozenset(
    {
        "authorization_exception",
        "es_rejected_execution_exception",
        "illegal_argument_exception",
        "index_not_found_exception",
        "mapper_parsing_exception",
        "parse_exception",
        "resource_already_exists_exception",
        "security_exception",
        "service_unavailable",
        "too_many_requests_exception",
        "version_conflict_engine_exception",
    }
)
_POLICY_PROPAGATION_ERROR_CODES = frozenset(
    {
        "authorization_exception",
        "security_exception",
    }
)


@dataclass(frozen=True, slots=True)
class _AossResponse:
    status: int
    body: bytes
    response_hint: str | None = None
    error_code: str | None = None


class OpenSearchServerlessSemanticBackend:
    """Persistent vector cache over an OpenSearch Serverless collection.

    Requests are signed with the runtime's standard AWS credential chain. The
    index is created lazily from the workload's private network boundary.
    """

    name = "opensearch-serverless"

    def __init__(
        self,
        endpoint: str,
        index_name: str,
        *,
        region_name: str,
        dimensions: int = 1024,
        session: Any | None = None,
        request: Callable[..., tuple[Any, ...]] | None = None,
        clock: Callable[[], datetime] = utc_now,
        timeout_seconds: float = 5.0,
        refresh_on_write: bool = False,
        delete_search_limit: int = 500,
        delete_batch_size: int = 100,
        policy_propagation_attempts: int = 4,
        policy_propagation_base_seconds: float = 0.25,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not endpoint:
            raise ValueError("endpoint is required")
        if not index_name:
            raise ValueError("index_name is required")
        if dimensions < 1:
            raise ValueError("dimensions must be positive")
        if delete_search_limit < 1:
            raise ValueError("delete_search_limit must be positive")
        if delete_batch_size < 1 or delete_batch_size > delete_search_limit:
            raise ValueError(
                "delete_batch_size must be positive and no greater than delete_search_limit"
            )
        if policy_propagation_attempts < 1:
            raise ValueError("policy_propagation_attempts must be positive")
        if policy_propagation_base_seconds < 0:
            raise ValueError("policy_propagation_base_seconds cannot be negative")
        self._endpoint = (
            endpoint.rstrip("/")
            if endpoint.startswith("https://")
            else f"https://{endpoint.rstrip('/')}"
        )
        self._index_name = index_name
        self._region_name = region_name
        self._dimensions = dimensions
        self._session_instance = session
        self._request_override = request
        self._clock = clock
        self._timeout_seconds = timeout_seconds
        # Classic AOSS VECTORSEARCH collections have a fixed visibility
        # interval and reject per-request refresh controls. Retain the
        # constructor argument for caller compatibility, but never send it.
        self._refresh_on_write = refresh_on_write
        self._delete_search_limit = delete_search_limit
        self._delete_batch_size = delete_batch_size
        self._policy_propagation_attempts = policy_propagation_attempts
        self._policy_propagation_base_seconds = policy_propagation_base_seconds
        self._sleep = sleep
        self._lock = threading.Lock()
        self._index_lock = threading.Lock()
        self._index_ready = False

    @property
    def dimensions(self) -> int:
        return self._dimensions

    @staticmethod
    def index_mapping(dimensions: int = 1024) -> dict[str, Any]:
        """Return the required vector-index mappings and settings."""
        return {
            "settings": {"index.knn": True},
            "mappings": {
                "dynamic": "strict",
                "properties": {
                    "embedding": {
                        "type": "knn_vector",
                        "dimension": dimensions,
                        "method": {
                            "name": "hnsw",
                            "engine": "faiss",
                            "space_type": "cosinesimil",
                        },
                    },
                    "partition_digest": {"type": "keyword"},
                    "namespace": {"type": "keyword"},
                    "cache_class": {"type": "keyword"},
                    "candidate_storage_key": {"type": "keyword"},
                    "candidate_digest": {"type": "keyword"},
                    "candidate_namespace": {"type": "keyword"},
                    "candidate_key_version": {"type": "keyword"},
                    "candidate_cache_class": {"type": "keyword"},
                    "payload": {"type": "text", "index": False},
                    "content_type": {"type": "keyword"},
                    "metadata_json": {"type": "text", "index": False},
                    "created_at": {"type": "integer"},
                    "expires_at": {"type": "integer"},
                },
            },
        }

    def ensure_index(self) -> None:
        """Idempotently create the index from a VPC-connected workload."""
        if self._index_ready:
            return
        with self._index_lock:
            if self._index_ready:
                return
            path = f"/{quote(self._index_name)}"
            response = self._request_with_metadata("HEAD", path)
            if response.status == 200:
                self._index_ready = True
                return
            if response.status != 404:
                raise self._operation_error("index check", response)
            response = self._request_with_metadata(
                "PUT",
                path,
                self.index_mapping(self._dimensions),
            )
            if response.status not in (200, 201):
                # Another runtime may have won the cross-process create race.
                check = self._request_with_metadata("HEAD", path)
                if check.status != 200:
                    raise self._operation_error("index creation", response)
            self._index_ready = True

    def lookup(self, query: SemanticQuery) -> SemanticCandidate | None:
        self.ensure_index()
        if len(query.embedding) != self._dimensions:
            raise ValueError("query embedding dimensions do not match index")
        filters = [
            {"term": {"partition_digest": query.key.digest}},
            {"term": {"namespace": query.key.namespace}},
            {"term": {"cache_class": query.key.cache_class.value}},
            {"range": {"expires_at": {"gt": int(self._clock().timestamp())}}},
        ]
        body = {
            "size": query.top_k,
            "_source": {"excludes": ["embedding"]},
            "query": {
                "knn": {
                    "embedding": {
                        "vector": list(query.embedding),
                        "k": query.top_k,
                        "filter": {"bool": {"filter": filters}},
                    }
                }
            },
        }
        response = self._request_with_metadata("POST", f"/{quote(self._index_name)}/_search", body)
        if response.status != 200:
            raise self._operation_error("semantic lookup", response)
        hits = json.loads(response.body).get("hits", {}).get("hits", [])
        if not hits:
            return None
        hit = hits[0]
        source = hit["_source"]
        # OpenSearch k-NN cosine scores are 1 / (2 - cosineSimilarity).
        score = float(hit.get("_score", 0.0))
        similarity = max(-1.0, min(1.0, 2.0 - (1.0 / score))) if score > 0 else -1.0
        normalized_similarity = max(0.0, min(1.0, (similarity + 1.0) / 2.0))
        key = CacheKey(
            cache_class=CacheClass(source["candidate_cache_class"]),
            namespace=source["candidate_namespace"],
            digest=source["candidate_digest"],
            key_version=source["candidate_key_version"],
        )
        return SemanticCandidate(
            key=key,
            payload=base64.b64decode(source["payload"]),
            similarity=normalized_similarity,
            created_at=datetime.fromtimestamp(int(source["created_at"]), tz=UTC),
            expires_at=datetime.fromtimestamp(int(source["expires_at"]), tz=UTC),
            content_type=source["content_type"],
            metadata=json.loads(source.get("metadata_json") or "{}"),
        )

    def put(self, query: SemanticQuery, candidate: SemanticCandidate) -> None:
        self.ensure_index()
        if len(query.embedding) != self._dimensions:
            raise ValueError("query embedding dimensions do not match index")
        body = {
            "embedding": list(query.embedding),
            "partition_digest": query.key.digest,
            "namespace": query.key.namespace,
            "cache_class": query.key.cache_class.value,
            "candidate_storage_key": candidate.key.storage_key,
            "candidate_digest": candidate.key.digest,
            "candidate_namespace": candidate.key.namespace,
            "candidate_key_version": candidate.key.key_version,
            "candidate_cache_class": candidate.key.cache_class.value,
            "payload": base64.b64encode(candidate.payload).decode("ascii"),
            "content_type": candidate.content_type,
            "metadata_json": json.dumps(dict(candidate.metadata), separators=(",", ":")),
            "created_at": int(candidate.created_at.timestamp()),
            "expires_at": int(candidate.expires_at.timestamp()),
        }
        bulk_payload = (
            json.dumps(
                {"index": {"_index": self._index_name}},
                separators=(",", ":"),
            )
            + "\n"
            + json.dumps(body, separators=(",", ":"))
            + "\n"
        ).encode("utf-8")
        response = self._request_with_metadata(
            "POST",
            "/_bulk",
            bulk_payload,
        )
        result = json.loads(response.body) if response.status == 200 else {}
        items = result.get("items", ())
        item = items[0].get("index", {}) if len(items) == 1 and isinstance(items[0], dict) else {}
        item_status = item.get("status")
        generated_id = item.get("_id")
        if (
            response.status != 200
            or result.get("errors") is not False
            or item_status not in (200, 201)
            or not self._valid_document_id(generated_id)
        ):
            raise self._operation_error(
                "semantic write",
                response,
                item_error=item.get("error"),
            )

    def delete(self, key: CacheKey) -> bool:
        self.ensure_index()
        deleted = self._delete_matching(
            {"term": {"candidate_storage_key": key.storage_key}},
            operation="semantic delete",
        )
        return deleted > 0

    def invalidate_partition(self, key: CacheKey) -> int:
        self.ensure_index()
        return self._delete_matching(
            {
                "bool": {
                    "filter": [
                        {"term": {"partition_digest": key.digest}},
                        {"term": {"namespace": key.namespace}},
                        {"term": {"cache_class": key.cache_class.value}},
                    ]
                }
            },
            operation="partition invalidation",
        )

    def purge_expired(self, *, before: datetime | None = None) -> int:
        self.ensure_index()
        cutoff = before or self._clock()
        return self._delete_matching(
            {"range": {"expires_at": {"lte": int(cutoff.timestamp())}}},
            operation="expiry purge",
        )

    def _delete_matching(self, query: dict[str, Any], *, operation: str) -> int:
        search = self._request_with_metadata(
            "POST",
            f"/{quote(self._index_name)}/_search",
            {
                "size": self._delete_search_limit,
                "track_total_hits": True,
                "_source": False,
                "sort": ["_doc"],
                "query": query,
            },
        )
        if search.status != 200:
            raise self._operation_error(f"{operation} search", search)
        result = json.loads(search.body)
        hits_section = result.get("hits", {})
        hits = hits_section.get("hits", ())
        total = hits_section.get("total", 0)
        total_value = total.get("value", 0) if isinstance(total, dict) else total
        total_relation = total.get("relation", "eq") if isinstance(total, dict) else "eq"
        if not isinstance(total_value, int) or total_value < 0:
            raise RuntimeError(f"OpenSearch {operation} returned an invalid hit count")
        if total_relation != "eq" or total_value > self._delete_search_limit:
            raise RuntimeError(
                f"OpenSearch {operation} exceeded bounded delete limit {self._delete_search_limit}"
            )
        document_ids = [
            hit.get("_id")
            for hit in hits
            if isinstance(hit, dict) and self._valid_document_id(hit.get("_id"))
        ]
        if len(document_ids) != total_value or len(set(document_ids)) != total_value:
            raise RuntimeError(f"OpenSearch {operation} returned incomplete document identifiers")
        deleted = 0
        for start in range(0, len(document_ids), self._delete_batch_size):
            batch = document_ids[start : start + self._delete_batch_size]
            payload = b"".join(
                (
                    json.dumps(
                        {"delete": {"_index": self._index_name, "_id": document_id}},
                        separators=(",", ":"),
                    )
                    + "\n"
                ).encode("utf-8")
                for document_id in batch
            )
            response = self._request_with_metadata(
                "POST",
                "/_bulk",
                payload,
            )
            result = json.loads(response.body) if response.status == 200 else {}
            items = result.get("items", ())
            statuses = [
                item.get("delete", {}).get("status") for item in items if isinstance(item, dict)
            ]
            if (
                response.status != 200
                or result.get("errors") is not False
                or len(statuses) != len(batch)
                or any(status not in (200, 404) for status in statuses)
            ):
                item_error = next(
                    (
                        item.get("delete", {}).get("error")
                        for item in items
                        if isinstance(item, dict)
                        and item.get("delete", {}).get("error") is not None
                    ),
                    None,
                )
                raise self._operation_error(
                    f"{operation} bulk delete",
                    response,
                    item_error=item_error,
                )
            deleted += sum(status == 200 for status in statuses)
        return deleted

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | bytes | None = None,
    ) -> tuple[int, bytes]:
        response = self._request_with_metadata(method, path, body)
        return response.status, response.body

    def _request_with_metadata(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | bytes | None = None,
    ) -> _AossResponse:
        response = self._request_once(method, path, body)
        for attempt in range(1, self._policy_propagation_attempts):
            if not self._is_policy_propagation_denial(response):
                break
            self._sleep(self._policy_propagation_base_seconds * (2 ** (attempt - 1)))
            response = self._request_once(method, path, body)
        return response

    def _request_once(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | bytes | None = None,
    ) -> _AossResponse:
        if self._request_override is not None:
            result = self._request_override(method, path, body)
            if len(result) == 2:
                status, raw = result
                hint = None
            elif len(result) == 3:
                status, raw, metadata = result
                hint = metadata.get("x-aoss-response-hint") if isinstance(metadata, dict) else None
            else:
                raise TypeError("request override must return (status, body[, headers])")
            return self._response(status, raw, response_hint=hint)
        from botocore.auth import SigV4Auth
        from botocore.awsrequest import AWSRequest

        payload = (
            b""
            if body is None
            else body
            if isinstance(body, bytes)
            else json.dumps(body, separators=(",", ":")).encode()
        )
        url = f"{self._endpoint}{path}"
        headers = {
            "content-type": (
                "application/x-ndjson" if isinstance(body, bytes) else "application/json"
            ),
            "host": self._endpoint.removeprefix("https://"),
            "x-amz-content-sha256": hashlib.sha256(payload).hexdigest(),
        }
        aws_request = AWSRequest(method=method, url=url, data=payload, headers=headers)
        credentials = self._credentials()
        SigV4Auth(credentials, "aoss", self._region_name).add_auth(aws_request)
        prepared = aws_request.prepare()
        request = Request(
            url,
            data=payload if method not in ("GET", "HEAD") else None,
            headers=dict(prepared.headers.items()),
            method=method,
        )
        try:
            with urlopen(request, timeout=self._timeout_seconds) as response:
                return self._response(
                    int(response.status),
                    response.read(),
                    response_hint=getattr(response, "headers", {}).get("x-aoss-response-hint"),
                )
        except HTTPError as error:
            return self._response(
                int(error.code),
                error.read(8192),
                response_hint=(error.headers or {}).get("x-aoss-response-hint"),
            )

    @classmethod
    def _response(
        cls,
        status: int,
        body: bytes,
        *,
        response_hint: Any = None,
    ) -> _AossResponse:
        hint = (
            response_hint
            if isinstance(response_hint, str) and response_hint in _ALLOWED_AOSS_RESPONSE_HINTS
            else None
        )
        return _AossResponse(
            status=int(status),
            body=body,
            response_hint=hint,
            error_code=cls._allowed_error_code(body),
        )

    @staticmethod
    def _allowed_error_code(raw: bytes | dict[str, Any] | None) -> str | None:
        if isinstance(raw, dict):
            decoded = raw
        else:
            try:
                decoded = json.loads(raw or b"{}")
            except (TypeError, ValueError):
                return None
        if not isinstance(decoded, dict):
            return None
        error = decoded.get("error")
        candidates = [
            error.get("type") if isinstance(error, dict) else error,
            decoded.get("type"),
            decoded.get("code"),
        ]
        return next(
            (
                candidate
                for candidate in candidates
                if isinstance(candidate, str) and candidate in _ALLOWED_AOSS_ERROR_CODES
            ),
            None,
        )

    @staticmethod
    def _valid_document_id(value: Any) -> bool:
        if not isinstance(value, str) or not value:
            return False
        try:
            return len(value.encode("utf-8")) <= 512
        except UnicodeEncodeError:
            return False

    @staticmethod
    def _is_policy_propagation_denial(response: _AossResponse) -> bool:
        return (
            response.status == 403
            and response.response_hint == "X01:gw-helper-deny"
            and response.error_code in _POLICY_PROPAGATION_ERROR_CODES
        )

    @classmethod
    def _operation_error(
        cls,
        operation: str,
        response: _AossResponse,
        *,
        item_error: Any = None,
    ) -> RuntimeError:
        error_code = cls._allowed_error_code(item_error) or response.error_code
        diagnostics = [f"status {response.status}"]
        if response.response_hint is not None:
            diagnostics.append(f"hint {response.response_hint}")
        if error_code is not None:
            diagnostics.append(f"code {error_code}")
        return RuntimeError(f"OpenSearch {operation} failed with " + ", ".join(diagnostics))

    def _credentials(self) -> Any:
        session = self._session()
        credentials = session.get_credentials()
        if credentials is None:
            raise RuntimeError("AWS credentials are required for OpenSearch Serverless")
        return credentials.get_frozen_credentials()

    def _session(self) -> Any:
        if self._session_instance is not None:
            return self._session_instance
        with self._lock:
            if self._session_instance is None:
                import boto3

                self._session_instance = boto3.Session(region_name=self._region_name)
        return self._session_instance
