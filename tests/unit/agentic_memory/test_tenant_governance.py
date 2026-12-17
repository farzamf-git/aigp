"""Tenant isolation and authorization contracts for reusable memory."""

from __future__ import annotations

import pytest

from agentic_harness.execution.memory import (
    GovernedMemoryStore,
    InMemoryMemoryStore,
    MemoryAccessContext,
    MemoryAuthorizationError,
    MemoryAuthorizationRequest,
    MemoryIsolationPolicy,
    MemoryOperation,
    MemoryRecordDraft,
    MemoryResourceType,
)


def _request(namespace: str) -> MemoryAuthorizationRequest:
    return MemoryAuthorizationRequest(
        operation=MemoryOperation.CREATE_RECORDS,
        resource_type=MemoryResourceType.NAMESPACE,
        memory_id="memory-1",
        namespace=namespace,
        context=MemoryAccessContext(tenant_scope="tenant-a"),
    )


def test_isolation_policy_allows_exact_tenant_and_approved_shared_prefix():
    policy = MemoryIsolationPolicy(
        require_actor_scope=False,
        shared_namespace_prefixes=("/system/approved/",),
    )

    policy.authorize(_request("/tenants/tenant-a/agents/quality/"))
    policy.authorize(_request("/system/approved/precedents/"))


def test_isolation_policy_rejects_cross_tenant_and_unapproved_system_scope():
    policy = MemoryIsolationPolicy(require_actor_scope=False)

    with pytest.raises(MemoryAuthorizationError, match="tenant scope mismatch"):
        policy.authorize(_request("/tenants/tenant-b/agents/quality/"))
    with pytest.raises(MemoryAuthorizationError, match="tenant scope mismatch"):
        policy.authorize(_request("/system/unreviewed/"))


def test_governed_batch_cannot_cross_namespace_authorization_boundaries():
    provider_called = False

    class Store(InMemoryMemoryStore):
        def create_records(self, records, *, client_token=None):
            nonlocal provider_called
            provider_called = True
            return super().create_records(records, client_token=client_token)

    store = GovernedMemoryStore(Store())
    drafts = (
        MemoryRecordDraft(
            request_identifier="tenant_a",
            namespace="/tenants/tenant-a/facts/",
            content="a",
        ),
        MemoryRecordDraft(
            request_identifier="tenant_b",
            namespace="/tenants/tenant-b/facts/",
            content="b",
        ),
    )

    with pytest.raises(ValueError, match="cannot span memory namespaces"):
        store.create_records(drafts)
    assert provider_called is False


def test_authorization_scope_values_are_never_emitted_as_evidence():
    context = MemoryAccessContext(
        tenant_ref="ref_tenant",
        tenant_scope="tenant-private",
        actor_scope="actor-private",
        session_scope="session-private",
    )

    assert context.as_event_attributes() == {"tenant_ref": "ref_tenant"}
    assert "tenant-private" not in repr(context.as_event_attributes())
