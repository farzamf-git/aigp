"""Internal normalization for Bedrock Managed Knowledge Base responses."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from agentic_harness.execution.rag.providers.bedrock_managed.errors import (
    malformed_response,
    safe_aws_request_id,
)
from agentic_harness.execution.rag.providers.bedrock_managed.models import (
    RawManagedRetrieval,
    RawManagedRetrievalItem,
)

_URI_FIELDS = {
    "confluenceLocation": "url",
    "customDocumentLocation": "id",
    "googleDriveLocation": "url",
    "kendraDocumentLocation": "uri",
    "oneDriveLocation": "url",
    "s3Location": "uri",
    "salesforceLocation": "url",
    "sharePointLocation": "url",
    "sqlLocation": "query",
    "webLocation": "url",
}


def normalize_retrieve_response(
    response: Mapping[str, Any],
    *,
    max_results: int,
    max_content_characters: int,
) -> RawManagedRetrieval:
    """Normalize one bounded Retrieve response without logging its content."""

    request_id = _request_id(response)
    raw_results = response.get("retrievalResults", ())
    if not isinstance(raw_results, Sequence) or isinstance(raw_results, (str, bytes)):
        raise malformed_response("retrieval", request_id=request_id)
    if len(raw_results) > max_results:
        raise malformed_response("retrieval", request_id=request_id)

    items: list[RawManagedRetrievalItem] = []
    for rank, raw in enumerate(raw_results, start=1):
        if not isinstance(raw, Mapping):
            raise malformed_response("retrieval", request_id=request_id)
        content, content_type = _content(
            raw.get("content"),
            request_id=request_id,
        )
        location_type, source_uri = _location(raw.get("location"))
        score = raw.get("score")
        if score is not None and (isinstance(score, bool) or not isinstance(score, (int, float))):
            raise malformed_response("retrieval", request_id=request_id)
        if score is not None and not 0 <= float(score) <= 1:
            raise malformed_response("retrieval", request_id=request_id)
        metadata = raw.get("metadata", {})
        if not isinstance(metadata, Mapping):
            raise malformed_response("retrieval", request_id=request_id)
        document_id = raw.get("documentId")
        if document_id is not None and not isinstance(document_id, str):
            raise malformed_response("retrieval", request_id=request_id)
        items.append(
            RawManagedRetrievalItem(
                rank=rank,
                content_type=content_type,
                score=float(score) if score is not None else None,
                truncated=len(content) > max_content_characters,
                content=content[:max_content_characters],
                document_id=document_id,
                location_type=location_type,
                source_uri=source_uri,
                metadata=_metadata(metadata),
            )
        )
    return RawManagedRetrieval(
        items=tuple(items),
        provider_request_id=request_id,
        has_more=bool(response.get("nextToken")),
    )


def _request_id(response: Mapping[str, Any]) -> str | None:
    metadata = response.get("ResponseMetadata")
    if not isinstance(metadata, Mapping):
        return None
    return safe_aws_request_id(metadata.get("RequestId") or metadata.get("RequestID"))


def _content(
    raw: object,
    *,
    request_id: str | None,
) -> tuple[str, str]:
    if not isinstance(raw, Mapping):
        raise malformed_response("retrieval", request_id=request_id)
    content_type = str(raw.get("type") or _inferred_content_type(raw)).upper()
    if content_type == "TEXT":
        value = raw.get("text")
        if not isinstance(value, str) or not value:
            raise malformed_response("retrieval", request_id=request_id)
        return value, "TEXT"
    if content_type == "ROW":
        row = raw.get("row")
        if not isinstance(row, Sequence) or isinstance(row, (str, bytes)):
            raise malformed_response("retrieval", request_id=request_id)
        value = "\n".join(_row_cell(cell, request_id=request_id) for cell in row)
        if not value:
            raise malformed_response("retrieval", request_id=request_id)
        return value, "ROW"
    # Release 1 deliberately rejects uninspected multimodal payloads.
    raise malformed_response("retrieval", request_id=request_id)


def _inferred_content_type(raw: Mapping[str, object]) -> str:
    if "text" in raw:
        return "TEXT"
    if "row" in raw:
        return "ROW"
    return "UNKNOWN"


def _row_cell(cell: object, *, request_id: str | None) -> str:
    if not isinstance(cell, Mapping):
        raise malformed_response("retrieval", request_id=request_id)
    column = cell.get("columnName")
    value = cell.get("columnValue")
    if not isinstance(column, str) or not isinstance(value, str):
        raise malformed_response("retrieval", request_id=request_id)
    return f"{column}: {value}"


def _location(raw: object) -> tuple[str | None, str | None]:
    if not isinstance(raw, Mapping):
        return None, None
    location_type = raw.get("type")
    normalized_type = str(location_type) if isinstance(location_type, str) else None
    for container, field in _URI_FIELDS.items():
        nested = raw.get(container)
        if isinstance(nested, Mapping) and isinstance(nested.get(field), str):
            return normalized_type, str(nested[field])
    return normalized_type, None


def _metadata(raw: Mapping[object, object]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in raw.items():
        if isinstance(key, str) and len(key) <= 256:
            normalized = _metadata_value(value, depth=0)
            if normalized is not _UNSUPPORTED:
                result[key] = normalized
    return result


_UNSUPPORTED = object()


def _metadata_value(value: object, *, depth: int) -> object:
    if depth > 6:
        return _UNSUPPORTED
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        normalized = [_metadata_value(item, depth=depth + 1) for item in value[:100]]
        return [item for item in normalized if item is not _UNSUPPORTED]
    if isinstance(value, Mapping):
        result: dict[str, object] = {}
        for key, nested in list(value.items())[:100]:
            if not isinstance(key, str) or len(key) > 256:
                continue
            normalized = _metadata_value(nested, depth=depth + 1)
            if normalized is not _UNSUPPORTED:
                result[key] = normalized
        return result
    return _UNSUPPORTED
