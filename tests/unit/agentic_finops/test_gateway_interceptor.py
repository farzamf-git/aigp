from __future__ import annotations

import base64
import json
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from agentic_harness.governance.finops import (
    AllocationContext,
    BudgetGuard,
    BudgetLimit,
    BudgetPolicy,
    BudgetScope,
    BudgetWindow,
    CostEstimate,
    EnforcementMode,
    FinOpsController,
    InMemoryBudgetLedger,
    InMemoryUsageSink,
    PricingStatus,
    UsageEvent,
    UsageKind,
)
from agentic_harness.governance.finops.integrations.gateway import (
    GatewayAdmission,
    GatewayFinOpsInterceptor,
    GatewayReservationSpec,
    GatewayResponse,
    GatewaySettlementOutcome,
    InMemoryGatewayCorrelationStore,
    build_request_interceptor,
    parse_response,
    parse_usage,
    provider_usage,
)


def event(body, *, request_id="request-1", response=False, content_type="application/json"):
    encoded = base64.b64encode(json.dumps(body).encode()).decode()
    key = "gatewayResponse" if response else "gatewayRequest"
    payload = (
        {"statusCode": 200, "contentType": content_type, "body": encoded}
        if response
        else {"path": "/v1/responses", "httpMethod": "POST", "headers": {}, "body": encoded}
    )
    return {"requestId": request_id, "http": {key: payload}}


def components(limit=Decimal("10")):
    ledger = InMemoryBudgetLedger()
    sink = InMemoryUsageSink()
    controller = FinOpsController(BudgetGuard(ledger), sink)
    allocation = AllocationContext(
        application="consumer",
        environment="test",
        use_case="gateway",
        agent_ref="agent-a",
    )
    policy = BudgetPolicy(
        ref="consumer-budget@v1",
        mode=EnforcementMode.ENFORCE,
        single_request_limit=Decimal("100"),
        limits=(
            BudgetLimit(
                scope=BudgetScope.AGENT,
                window=BudgetWindow.MONTH,
                amount=limit,
            ),
        ),
        required_scopes=(BudgetScope.AGENT,),
    )
    return controller, ledger, sink, allocation, policy


def build(*, limit=Decimal("10"), amount=Decimal("1"), priced=True):
    controller, ledger, sink, allocation, policy = components(limit)
    correlation = InMemoryGatewayCorrelationStore()

    def admission(request):
        return GatewayAdmission(
            reservations=(
                GatewayReservationSpec(
                    name="model",
                    estimate=CostEstimate(
                        amount=amount,
                        pricing_status=(
                            PricingStatus.PRICED if priced else PricingStatus.UNPRICED
                        ),
                        rate_card_version="test",
                    ),
                    allocation=allocation.model_copy(update={"model_ref": request.model}),
                    policy=policy,
                ),
            ),
            metadata={"consumer": "consumer-a" if request.model == "claude" else "demo"},
        )

    def usage(document, response, normalized, reservations):
        del document, response
        reservation = reservations[0]
        return (
            UsageEvent(
                event_id=f"usage-{reservation.reservation_id}",
                kind=UsageKind.MODEL,
                service="model",
                operation="invoke",
                quantities=normalized.quantities(),
                estimate=CostEstimate(
                    amount=Decimal("0.25"),
                    rate_card_version="test",
                ),
                allocation=reservation.allocation,
            ),
        )

    return (
        GatewayFinOpsInterceptor(
            controller,
            correlation,
            admission_planner=admission,
            usage_planner=usage,
        ),
        correlation,
        ledger,
        sink,
    )


def test_request_reserves_and_response_settles_actual_cost() -> None:
    interceptor, correlation, ledger, sink = build()
    request = event({"model": "gpt-5.6"})
    assert interceptor.request(request) == {"interceptorOutputVersion": "1.0", "http": {}}
    reservation = next(iter(ledger._reservations.values()))
    assert ledger.snapshots(reservation)[0].reserved == Decimal("1")

    response = event(
        {
            "model": "gpt-5.6",
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 20,
                "prompt_tokens_details": {"cached_tokens": 40},
            },
        },
        response=True,
    )
    interceptor.response(response)

    snapshot = ledger.snapshots(reservation)[0]
    assert snapshot.reserved == 0
    assert snapshot.spent == Decimal("0.25")
    assert correlation.get("request-1").status == "settled"
    assert sink.events[0].quantities["cache_read_input_tokens"] == 40


def test_duplicate_request_and_response_are_idempotent() -> None:
    interceptor, correlation, ledger, sink = build()
    request = event({"model": "claude"})
    interceptor.request(request)
    interceptor.request(request)
    assert len(ledger._reservations) == 1
    assert sum(item.status.value == "reserved" for item in ledger._reservations.values()) == 1

    response = event(
        {"model": "claude", "usage": {"input_tokens": 10, "output_tokens": 2}},
        response=True,
    )
    interceptor.response(response)
    interceptor.response(response)
    assert len(sink.events) == 1
    assert correlation.get("request-1").status == "settled"


def test_replayed_request_cannot_change_admitted_input() -> None:
    interceptor, _correlation, ledger, _sink = build()
    interceptor.request(event({"model": "claude"}))
    denied = interceptor.request(event({"model": "different-model"}))
    assert denied["http"]["transformedGatewayResponse"]["statusCode"] == 409
    assert len(ledger._reservations) == 1


def test_settled_request_cannot_dispatch_again_without_new_reservation() -> None:
    interceptor, _correlation, ledger, _sink = build()
    request = event({"model": "claude"})
    interceptor.request(request)
    interceptor.response(
        event({"model": "claude", "usage": {"input_tokens": 10}}, response=True)
    )
    denied = interceptor.request(request)
    assert denied["http"]["transformedGatewayResponse"]["statusCode"] == 409
    assert len(ledger._reservations) == 1


@pytest.mark.parametrize("raced_lookup", (False, True))
def test_retained_expired_request_cannot_dispatch_again(monkeypatch, raced_lookup) -> None:
    interceptor, correlation, ledger, sink = build()
    clock = {"now": int(time.time())}
    correlation._clock = lambda: clock["now"]
    monkeypatch.setattr(
        "agentic_harness.governance.finops.integrations.gateway.interceptor.time",
        SimpleNamespace(time=lambda: clock["now"]),
    )
    request = event({"model": "claude"})
    interceptor.request(request)
    reservation = next(iter(ledger._reservations.values()))
    deadline = correlation.get("request-1").expires_at
    clock["now"] = deadline
    if raced_lookup:
        original_get = correlation.get
        first_lookup = True

        def miss_then_read(request_id):
            nonlocal first_lookup
            if first_lookup:
                first_lookup = False
                return None
            return original_get(request_id)

        monkeypatch.setattr(correlation, "get", miss_then_read)

    denied = interceptor.request(request)

    assert denied["http"]["transformedGatewayResponse"]["statusCode"] == 409
    assert len(ledger._reservations) == 1
    assert correlation.get("request-1").expires_at == deadline
    assert ledger.snapshots(reservation)[0].reserved == Decimal("1")
    assert not sink.events
    reconciled = interceptor.reconcile_expired()
    assert reconciled.settled == 1 and reconciled.failed == 0
    assert ledger.snapshots(reservation)[0].spent == Decimal("1")


def test_lost_correlation_write_response_keeps_durable_reservation() -> None:
    interceptor, correlation, ledger, _sink = build()
    original = correlation.put_if_absent

    def write_then_lose_response(*args, **kwargs):
        original(*args, **kwargs)
        raise TimeoutError("write response lost")

    correlation.put_if_absent = write_then_lose_response
    import pytest

    with pytest.raises(TimeoutError, match="write response lost"):
        interceptor.request(event({"model": "claude"}))
    reservation = next(iter(ledger._reservations.values()))
    assert ledger.snapshots(reservation)[0].reserved == Decimal("1")
    assert correlation.get("request-1").document["request_digest"]
    correlation.put_if_absent = original
    assert interceptor.request(event({"model": "claude"}))["http"] == {}


def test_orphaned_closed_reservation_does_not_admit_free_retry() -> None:
    interceptor, correlation, ledger, _sink = build()
    request = event({"model": "claude"})
    interceptor.request(request)
    reservation = next(iter(ledger._reservations.values()))
    ledger.release(reservation)
    correlation._records.clear()
    denied = interceptor.request(request)
    assert denied["http"]["transformedGatewayResponse"]["statusCode"] == 409
    assert ledger.snapshots(reservation)[0].reserved == 0


def test_unpriced_target_is_denied_before_reservation() -> None:
    interceptor, _correlation, ledger, _sink = build(priced=False)
    result = interceptor.request(event({"model": "unpriced"}))
    assert result["http"]["transformedGatewayResponse"]["statusCode"] == 400
    assert not ledger._reservations


def test_request_handler_denies_malformed_request_for_known_protocol() -> None:
    interceptor, _correlation, ledger, _sink = build()
    result = build_request_interceptor(interceptor)(
        {"requestId": "malformed", "http": {"gatewayRequest": {"body": "not-base64"}}}
    )
    transformed = result["http"]["transformedGatewayResponse"]
    assert transformed["statusCode"] == 503
    assert not ledger._reservations


def test_budget_denial_releases_related_reservation_set() -> None:
    interceptor, _correlation, ledger, _sink = build(limit=Decimal("0.5"))
    result = interceptor.request(event({"model": "gpt-5.6"}))
    assert result["http"]["transformedGatewayResponse"]["statusCode"] == 403
    assert not ledger._reservations


def test_unknown_response_commits_conservative_reserve() -> None:
    interceptor, correlation, ledger, _sink = build()
    interceptor.request(event({"model": "gpt-5.6"}))
    reservation = next(iter(ledger._reservations.values()))
    interceptor._outcome_classifier = lambda response: GatewaySettlementOutcome.UNKNOWN
    interceptor.response(event({"error": "timeout"}, response=True))
    snapshot = ledger.snapshots(reservation)[0]
    assert snapshot.spent == Decimal("1")
    assert correlation.get("request-1").status == "settled"


def test_two_consumers_supply_distinct_policy_and_profile_data() -> None:
    consumer_a, _, _, _ = build(limit=Decimal("250"), amount=Decimal("3"))
    demo, _, _, _ = build(limit=Decimal("60"), amount=Decimal("0.10"))
    consumer_a.request(event({"model": "claude"}, request_id="consumer-a"))
    demo.request(event({"model": "gpt-5.6"}, request_id="demo"))
    assert consumer_a._correlation.get("consumer-a").document["metadata"] == {
        "consumer": "consumer-a"
    }
    assert demo._correlation.get("demo").document["metadata"] == {"consumer": "demo"}


def test_expired_context_is_left_for_reconciliation() -> None:
    clock = {"now": 100}
    store = InMemoryGatewayCorrelationStore(clock=lambda: clock["now"])
    assert store.put_if_absent("expired", {"reservations": []}, ttl_seconds=5)
    clock["now"] = 106
    claim = store.claim_settlement("expired", lease_seconds=10)
    assert not claim.acquired and claim.reason == "expired"
    assert [record.request_id for record in store.expired_unsettled()] == ["expired"]


def test_expired_settlement_worker_cannot_overwrite_new_lease() -> None:
    clock = {"now": 100}
    store = InMemoryGatewayCorrelationStore(clock=lambda: clock["now"])
    assert store.put_if_absent("leased", {"reservations": []}, ttl_seconds=100)
    first = store.claim_settlement("leased", lease_seconds=5)
    clock["now"] = 106
    second = store.claim_settlement("leased", lease_seconds=5)

    assert first.acquired and second.acquired
    try:
        store.mark_settled(
            "leased",
            outcome="stale",
            lease_token=first.lease_token or "",
        )
    except ValueError as error:
        assert "lease" in str(error)
    else:
        raise AssertionError("stale lease should not settle the replacement claim")
    store.mark_settled(
        "leased",
        outcome="current",
        lease_token=second.lease_token or "",
    )
    assert store.get("leased").outcome == "current"


def test_expired_context_is_conservatively_reconciled_once() -> None:
    clock = {"now": 100}
    controller, ledger, _sink, allocation, policy = components()
    store = InMemoryGatewayCorrelationStore(clock=lambda: clock["now"])

    def admission(_request):
        return GatewayAdmission(
            reservations=(
                GatewayReservationSpec(
                    name="model",
                    estimate=CostEstimate(amount=Decimal("1"), rate_card_version="test"),
                    allocation=allocation,
                    policy=policy,
                ),
            )
        )

    interceptor = GatewayFinOpsInterceptor(
        controller,
        store,
        admission_planner=admission,
        usage_planner=lambda *_args: (),
        correlation_ttl_seconds=5,
        settlement_lease_seconds=2,
    )
    interceptor.request(event({"model": "gpt-5.6"}, request_id="expired-once"))
    reservation = next(iter(ledger._reservations.values()))
    clock["now"] = 106

    first = interceptor.reconcile_expired()
    second = interceptor.reconcile_expired()

    assert first.settled == 1 and first.failed == 0
    assert second.scanned == 0
    assert ledger.snapshots(reservation)[0].spent == Decimal("1")


def test_settlement_lease_must_be_shorter_than_the_correlation_ttl() -> None:
    controller, _ledger, _sink, _allocation, _policy = components()
    with pytest.raises(ValueError, match="shorter than the correlation TTL"):
        GatewayFinOpsInterceptor(
            controller,
            InMemoryGatewayCorrelationStore(),
            admission_planner=lambda _request: None,
            usage_planner=lambda *_args: (),
            correlation_ttl_seconds=60,
            settlement_lease_seconds=60,
        )


def test_response_after_expiry_settles_conservatively_instead_of_losing_it() -> None:
    interceptor, correlation, ledger, sink = build()
    clock = {"now": int(time.time())}
    correlation._clock = lambda: clock["now"]
    interceptor.request(event({"model": "claude"}))
    clock["now"] += 901
    response = event({"model": "claude", "usage": {"input_tokens": 1}}, response=True)
    output = interceptor.response(response)
    assert output == {"interceptorOutputVersion": "1.0", "http": {}}
    record = correlation.get("request-1")
    assert (record.status, record.outcome) == ("settled", "reconciled-conservative")
    assert sum(ledger._actuals.values()) == Decimal("1") and not sink.events
    assert interceptor.reconcile_expired().settled == 0  # settled once, not twice


def test_mark_settled_repeat_is_idempotent_and_a_different_outcome_is_refused() -> None:
    store = InMemoryGatewayCorrelationStore()
    assert store.put_if_absent("once", {"reservations": []}, ttl_seconds=100)
    claim = store.claim_settlement("once", lease_seconds=5)
    first = store.mark_settled("once", outcome="success", lease_token=claim.lease_token or "")
    assert store.mark_settled("once", outcome="success", lease_token=claim.lease_token or "") == first
    with pytest.raises(ValueError):
        store.mark_settled("once", outcome="unknown", lease_token=claim.lease_token or "")


def test_attempt_seq_is_part_of_the_reservation_idempotency_key() -> None:
    def reservation_ids(attempt_seq):
        controller, ledger, _sink, allocation, policy = components()
        spec = GatewayReservationSpec(
            name="model",
            estimate=CostEstimate(amount=Decimal("1"), rate_card_version="test"),
            allocation=allocation,
            policy=policy,
        )
        interceptor = GatewayFinOpsInterceptor(
            controller,
            InMemoryGatewayCorrelationStore(),
            admission_planner=lambda _r: GatewayAdmission((spec,), attempt_seq=attempt_seq),
            usage_planner=lambda *_args: (),
        )
        interceptor.request(event({"model": "claude"}))
        interceptor.request(event({"model": "claude"}))  # a retry of the same attempt
        return set(ledger._reservations)

    assert len(reservation_ids(0)) == len(reservation_ids(1)) == 1
    assert reservation_ids(0) != reservation_ids(1)


def test_orphaned_reservation_is_conservatively_reconciled() -> None:
    interceptor, correlation, ledger, _sink = build()
    interceptor.request(event({"model": "gpt-5.6"}, request_id="orphaned"))
    reservation = next(iter(ledger._reservations.values()))
    correlation._records.clear()
    ledger._gateway_expirations[reservation.reservation_id] = (
        datetime.now(UTC) - timedelta(seconds=1)
    )

    result = interceptor.reconcile_expired()

    assert result.scanned == 1
    assert result.settled == 1
    assert ledger.snapshots(reservation)[0].reserved == 0
    assert ledger.snapshots(reservation)[0].spent == Decimal("1")


def test_anthropic_buffered_sse_merges_cache_usage() -> None:
    raw = (
        'event: message_start\ndata: {"message":{"model":"claude-sonnet","usage":'
        '{"input_tokens":100,"cache_read_input_tokens":20}}}\n\n'
        'event: message_delta\ndata: {"usage":{"output_tokens":12,'
        '"cache_creation_input_tokens":5}}\n\n'
        "data: [DONE]\n\n"
    )
    encoded = base64.b64encode(raw.encode()).decode()
    response = parse_response(
        {
            "requestId": "sse",
            "http": {
                "gatewayResponse": {
                    "statusCode": 200,
                    "contentType": "text/event-stream",
                    "body": encoded,
                }
            },
        }
    )
    usage = parse_usage(response)
    assert usage.model == "anthropic.claude-sonnet"
    assert usage.input_tokens == 100
    assert usage.output_tokens == 12
    assert usage.cache_read_input_tokens == 20
    assert usage.cache_write_5m_input_tokens == 5


def test_provider_usage_reads_the_headers_first_then_the_body_and_never_invents_a_receipt():
    def response(body, headers=None):
        return GatewayResponse("http", "request-1", base64.b64encode(json.dumps(body).encode()).decode(),
                               headers or {}, 200, "application/json")

    anthropic = {"usage": {"input_tokens": 100, "output_tokens": 10}}
    headers = {"x-amzn-bedrock-input-token-count": "7", "x-amzn-bedrock-output-token-count": "3"}
    usage, source = provider_usage(response(anthropic, headers))
    assert (usage.input_tokens, usage.output_tokens, source) == (7, 3, "provider-header")
    usage, source = provider_usage(response(anthropic, {**headers, "x-amzn-bedrock-input-token-count": "-1"}))
    assert (usage.input_tokens, usage.output_tokens, source) == (100, 10, "provider-body")  # malformed header
    usage, source = provider_usage(response({"usage": {"inputTokens": 4, "outputTokens": 6, "totalTokens": 10}}))
    assert (usage.input_tokens, usage.output_tokens, source) == (4, 6, "provider-body")  # Converse shape
    for body in ({"answer": "hi"}, {"usage": {"input_tokens": 1}}, {"usage": {"input_tokens": True,
                                                                              "output_tokens": 1}}):
        assert provider_usage(response(body)) == (None, "missing")


def test_a_missing_gateway_request_id_raises_instead_of_using_the_lambda_request_id():
    from agentic_harness.governance.finops.integrations.gateway import GatewayEventError
    from agentic_harness.governance.finops.integrations.gateway.events import request_id

    with pytest.raises(GatewayEventError):
        request_id({"http": {}}, SimpleNamespace(aws_request_id="lambda-request"))
