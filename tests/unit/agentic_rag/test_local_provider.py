"""Deterministic local retrieval and lifecycle behavior."""

from __future__ import annotations

from datetime import timedelta

from agentic_harness.execution.rag import (
    IngestionRequest,
    RAGGovernance,
    SourceManifest,
    SourceObjectRef,
)

from .conftest import NOW, make_provider, make_request, make_scope, make_state


def test_local_provider_is_deterministic_and_tenant_filtered() -> None:
    provider = make_provider()
    state = make_state()
    request = make_request()
    scope = make_scope()
    prepared_request = RAGGovernance(clock=lambda: NOW).prepare_retrieval(
        request,
        scope,
        state,
        provider.capabilities(),
    ).provider_request

    first = provider.retrieve(prepared_request, scope)
    second = provider.retrieve(prepared_request, scope)

    assert first == second
    assert [item.source_ref for item in first.items] == ["source:retention"]


def test_local_ingestion_is_idempotent() -> None:
    provider = make_provider()
    request = IngestionRequest(
        corpus=make_state().definition.ref,
        revision_id="revision-2",
        manifest=SourceManifest(
            digest="b" * 64,
            sources=(
                SourceObjectRef(
                    source_ref="source:new",
                    version_ref="version-1",
                    checksum="c" * 64,
                    media_type="application/pdf",
                    classification="internal",
                    acquired_at=NOW - timedelta(minutes=1),
                ),
            ),
            created_at=NOW,
        ),
        idempotency_key="policy:revision-2:" + "b" * 64,
    )

    first = provider.start(request)
    second = provider.start(request)

    assert first == second
    assert first.status.value == "complete"
    assert first.processed_sources == 1
