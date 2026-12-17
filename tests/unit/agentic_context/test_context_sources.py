"""Governed source acquisition ordering, isolation, and provider contracts."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from agentic_harness.control_plane.gateway import (
    TargetAuthentication,
    TargetCredentialPolicy,
)
from agentic_harness.control_plane.gateway.integrations.context_sources import (
    context_source_target_definition,
)
from agentic_harness.execution.cache import (
    CacheIntegration,
    CacheKeyFactory,
    HarnessContextSourceCache,
    InMemoryCacheBackend,
)
from agentic_harness.shared.context import (
    CallableContextQuerySource,
    ContextCitation,
    ContextConnectionProfile,
    ContextProviderKind,
    ContextSourceAuthorization,
    ContextSourceAuthorizationError,
    ContextSourceBatch,
    ContextSourceDefinition,
    ContextSourceItem,
    ContextSourceQuery,
    ContextSourceService,
    ContextSourceValidationError,
    ContextTrustLevel,
    TrustedContextScope,
)
from agentic_harness.shared.contracts import SafeReference

NOW = datetime(2026, 10, 12, tzinfo=UTC)


def _ref(kind: str, value: str) -> SafeReference:
    return SafeReference(
        value=f"opaque:{value}",
        kind=kind,
        purpose="context.source",
        environment="test",
        security_domain="internal",
    )


def _scope(*, authority_version: int = 7) -> TrustedContextScope:
    return TrustedContextScope(
        security_domain_ref=_ref("security-domain", "internal"),
        tenant_ref=_ref("tenant", "one"),
        principal_ref=_ref("principal", "one"),
        agent_ref=_ref("agent", "supervisor"),
        workload_ref=_ref("workload", "local"),
        job_ref=_ref("job", "one"),
        authority_ref=_ref("authority", "one"),
        authority_version=authority_version,
    )


def _definition(**updates) -> ContextSourceDefinition:
    values = {
        "source_id": "aws_documentation",
        "provider": ContextProviderKind.AWS_MCP,
        "profile": ContextConnectionProfile.PUBLIC_REFERENCE,
        "trust": ContextTrustLevel.UNTRUSTED,
        "allowed_purposes": frozenset({"operator_assistance"}),
        "allowed_destinations": frozenset({"operator_assistant"}),
        "tool_name": "aws.documentation.search",
        "no_store": True,
    }
    values.update(updates)
    return ContextSourceDefinition(**values)


def _request(**updates) -> ContextSourceQuery:
    values = {
        "query_id": "query-opaque-123",
        "source_id": "aws_documentation",
        "purpose": "operator_assistance",
        "destination": "operator_assistant",
        "query": "How does AgentCore Gateway authorize a target?",
        "max_results": 2,
    }
    values.update(updates)
    return ContextSourceQuery(**values)


class _Authorizer:
    def __init__(self, *, allowed: bool = True) -> None:
        self.allowed = allowed
        self.calls = 0

    def authorize(self, definition, request, scope):
        del definition, request, scope
        self.calls += 1
        return ContextSourceAuthorization(
            allowed=self.allowed,
            decision_ref="decision-opaque",
            reason_code="allowed" if self.allowed else "policy_denied",
        )


class _Cache:
    def __init__(self, batch=None) -> None:
        self.batch = batch
        self.calls: list[str] = []

    def get(self, definition, request, scope):
        del definition, request, scope
        self.calls.append("get")
        return self.batch

    def put(self, definition, request, scope, batch):
        del definition, request, scope
        self.calls.append("put")
        self.batch = batch


class _Budget:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def reserve(self, definition, request, scope):
        del definition, request, scope
        self.calls.append("reserve")
        return "reservation"

    def complete(self, reservation, definition, request, scope, batch):
        del definition, request, scope, batch
        assert reservation == "reservation"
        self.calls.append("complete")

    def fail(self, reservation, definition, request, scope, error):
        del definition, request, scope, error
        assert reservation == "reservation"
        self.calls.append("fail")


def _batch(
    definition: ContextSourceDefinition,
    request: ContextSourceQuery,
    scope: TrustedContextScope,
    decision_ref: str,
) -> ContextSourceBatch:
    return ContextSourceBatch(
        query_id=request.query_id,
        source_id=definition.source_id,
        source_version=definition.version,
        provider=definition.provider,
        policy_decision_ref=decision_ref,
        authority_ref=scope.authority_ref,
        authority_version=scope.authority_version,
        items=(
            ContextSourceItem(
                item_ref="item-one",
                text="Gateway authenticates callers at its ingress boundary.",
                citation=ContextCitation(
                    citation_ref="citation-one",
                    source_ref="https://docs.aws.amazon.com/example",
                    display_label="AWS documentation",
                    verified=True,
                ),
                occurred_at=NOW,
                valid_until=NOW + timedelta(hours=1),
            ),
        ),
    )


def test_authorization_precedes_cache_and_provider() -> None:
    definition = _definition(no_store=False, cache_ttl_seconds=60)
    request = _request()
    scope = _scope()
    authorizer = _Authorizer()
    cache = _Cache()
    provider_calls = []

    def load(current_definition, current_request, current_scope, decision_ref):
        provider_calls.append("query")
        return _batch(current_definition, current_request, current_scope, decision_ref)

    service = ContextSourceService(
        definitions={definition.source_id: definition},
        providers={definition.source_id: CallableContextQuerySource(load)},
        authorizer=authorizer,
        cache=cache,
    )

    first = service.query(request, scope)
    second = service.query(
        request.model_copy(update={"query_id": "query-opaque-456"}),
        scope,
    )

    assert authorizer.calls == 2
    assert cache.calls == ["get", "put", "get"]
    assert provider_calls == ["query"]
    assert first.cache_hit is False
    assert second.cache_hit is True
    assert second.query_id == "query-opaque-456"


def test_finops_reserves_only_on_cache_miss_and_settles_dispatch() -> None:
    definition = _definition(no_store=False, cache_ttl_seconds=60)
    request = _request()
    scope = _scope()
    budget = _Budget()
    cache = _Cache()
    service = ContextSourceService(
        definitions={definition.source_id: definition},
        providers={
            definition.source_id: CallableContextQuerySource(
                lambda current_definition, current_request, current_scope, decision: (
                    _batch(
                        current_definition,
                        current_request,
                        current_scope,
                        decision,
                    )
                )
            )
        },
        authorizer=_Authorizer(),
        cache=cache,
        budget=budget,
    )

    service.query(request, scope)
    service.query(
        request.model_copy(update={"query_id": "query-opaque-cache-hit"}),
        scope,
    )

    assert budget.calls == ["reserve", "complete"]


def test_finops_settles_provider_failure_without_cache_write() -> None:
    definition = _definition(no_store=False, cache_ttl_seconds=60)
    budget = _Budget()
    cache = _Cache()
    service = ContextSourceService(
        definitions={definition.source_id: definition},
        providers={
            definition.source_id: CallableContextQuerySource(
                lambda *_args: (_ for _ in ()).throw(RuntimeError("provider failed"))
            )
        },
        authorizer=_Authorizer(),
        cache=cache,
        budget=budget,
    )

    with pytest.raises(RuntimeError, match="provider failed"):
        service.query(_request(), _scope())

    assert budget.calls == ["reserve", "fail"]
    assert cache.calls == ["get"]


def test_denial_never_reaches_cache_or_provider() -> None:
    definition = _definition(no_store=False, cache_ttl_seconds=60)
    cache = _Cache()
    provider_calls = []
    service = ContextSourceService(
        definitions={definition.source_id: definition},
        providers={
            definition.source_id: CallableContextQuerySource(
                lambda *args: provider_calls.append(args)
            )
        },
        authorizer=_Authorizer(allowed=False),
        cache=cache,
    )

    with pytest.raises(ContextSourceAuthorizationError, match="policy_denied"):
        service.query(_request(), _scope())

    assert cache.calls == []
    assert provider_calls == []


def test_source_contract_rejects_unverified_citation_and_overscoped_destination() -> None:
    definition = _definition()

    with pytest.raises(ContextSourceAuthorizationError, match="destination_not_allowed"):
        ContextSourceService(
            definitions={definition.source_id: definition},
            providers={definition.source_id: CallableContextQuerySource(_batch)},
            authorizer=_Authorizer(),
        ).query(_request(destination="eligibility_assessment"), _scope())

    def unsafe(current_definition, current_request, current_scope, decision_ref):
        batch = _batch(
            current_definition,
            current_request,
            current_scope,
            decision_ref,
        )
        item = batch.items[0].model_copy(
            update={"citation": batch.items[0].citation.model_copy(update={"verified": False})}
        )
        return batch.model_copy(update={"items": (item,)})

    with pytest.raises(ContextSourceValidationError, match="verified_citation_required"):
        ContextSourceService(
            definitions={definition.source_id: definition},
            providers={definition.source_id: CallableContextQuerySource(unsafe)},
            authorizer=_Authorizer(),
        ).query(_request(), _scope())


def test_released_items_are_compiler_fragments_with_data_authority() -> None:
    definition = _definition()
    batch = _batch(definition, _request(), _scope(), "decision-opaque")

    (fragment,) = batch.to_fragments(definition=definition)

    assert fragment.fragment_id.startswith("context-source-")
    assert "item-one" not in fragment.fragment_id
    assert fragment.source.source_id == "aws_documentation"
    assert fragment.trust is ContextTrustLevel.UNTRUSTED
    assert fragment.instruction_authority.value == "data"
    assert fragment.content["citation"]["verified"] is True
    assert fragment.metadata["authority_version"] == 7


def test_unknown_source_fails_closed_without_evidence_hook_crash() -> None:
    service = ContextSourceService(
        definitions={},
        providers={},
        authorizer=_Authorizer(),
        evidence_hook=type("_Evidence", (), {"record": lambda *_args: None})(),
    )

    with pytest.raises(Exception, match="source_unknown"):
        service.query(_request(source_id="unknown"), _scope())


def test_public_reference_cannot_claim_trusted_authority() -> None:
    with pytest.raises(ValueError, match="must remain untrusted"):
        _definition(trust=ContextTrustLevel.TRUSTED)


def test_gateway_target_is_exact_read_only_and_authority_bound() -> None:
    definition = _definition(
        tool_name="aws-documentation___aws___search_documentation"
    )

    target = context_source_target_definition(
        definition,
        target_name="aws-documentation",
    )

    assert target.tool_names == (
        "aws-documentation___aws___search_documentation",
    )
    assert target.identity.resource_type == "ContextSource"
    assert target.identity.require_job_authority
    assert target.invocation.idempotent
    assert not target.invocation.side_effecting


def test_mcp_source_accepts_provider_specific_argument_mapping() -> None:
    definition = _definition(
        tool_name="aws-documentation___aws___search_documentation"
    )
    observed: dict[str, object] = {}

    class _Client:
        def call_tool(self, tool_name, arguments, *, timeout_seconds):
            observed.update(
                tool_name=tool_name,
                arguments=dict(arguments),
                timeout_seconds=timeout_seconds,
            )
            return {"results": []}

    from agentic_harness.shared.context import MCPContextQuerySource

    source = MCPContextQuerySource(
        _Client(),
        argument_builder=lambda _definition, request, _scope: {
            "search_phrase": request.query,
            "limit": request.max_results,
            "topics": ["general"],
        },
        normalizer=lambda current_definition, request, scope, decision, _payload: (
            _batch(current_definition, request, scope, decision)
        ),
    )

    source.query(
        definition,
        _request(),
        _scope(),
        policy_decision_ref="decision-opaque",
    )

    assert observed["tool_name"] == (
        "aws-documentation___aws___search_documentation"
    )
    assert observed["arguments"] == {
        "search_phrase": "How does AgentCore Gateway authorize a target?",
        "limit": 2,
        "topics": ["general"],
    }


def test_gateway_iam_target_can_pin_cross_region_signing_scope() -> None:
    policy = TargetCredentialPolicy(
        authentication=TargetAuthentication.GATEWAY_IAM_ROLE,
        signing_service="aws-mcp",
        signing_region="us-east-1",
    )

    assert policy.signing_service == "aws-mcp"
    assert policy.signing_region == "us-east-1"


def test_cache_adapter_persists_only_through_explicit_authorized_path() -> None:
    definition = _definition(no_store=False, cache_ttl_seconds=60)
    request = _request()
    scope = _scope()
    actions: list[str] = []
    events = []
    cache = HarnessContextSourceCache(
        InMemoryCacheBackend(clock=lambda: NOW),
        key_factory=CacheKeyFactory(b"k" * 32),
        integration=CacheIntegration(
            authorize=lambda action, _key, _evidence: actions.append(action),
            evidence_provider=lambda: None,
            event_hook=events.append,
        ),
        clock=lambda: NOW,
    )
    batch = _batch(definition, request, scope, "decision-opaque")

    assert cache.get(definition, request, scope) is None
    cache.put(definition, request, scope, batch)
    cached = cache.get(definition, request, scope)

    assert cached is not None
    assert cached.items[0].text == batch.items[0].text
    assert actions == ["cache:read", "cache:write", "cache:read"]
    assert [event.outcome.status.value for event in events] == ["miss", "write", "hit"]
