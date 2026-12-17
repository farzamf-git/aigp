"""Health evaluation: liveness freshness, dependency degradation, fleet summaries and AWS health adapters."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from threading import Event

import pytest

from agentic_harness.governance.health import (
    AgentCoreControlPlaneAdapter,
    AgentCoreRuntimeObservabilityAdapter,
    ApplicationSignalsSloAdapter,
    AwsHealthEventAdapter,
    ComponentKind,
    ComponentRef,
    DependencyCriticality,
    HealthCheckRequest,
    HealthDependency,
    HealthFacet,
    HealthPolicy,
    HealthProducerKind,
    HealthScope,
    HealthService,
    HealthSignal,
    HealthStatus,
    InMemoryHealthStore,
    RuntimeComputeType,
    RuntimeHealthResponder,
    RuntimeHeartbeat,
    RuntimePlatformVersion,
    agentcore_service_capacity_signal,
    aggregate_health,
    canary_run_signal,
    cloudtrail_governance_signal,
    component_from_route_target,
    durable_signal,
    evaluation_signal,
    finops_advisory_signal,
)
from agentic_harness_testing.aws_shapes import shaped


def _component() -> ComponentRef:
    return ComponentRef(
        component_id="eligibility-assessment",
        kind=ComponentKind.AGENT,
        environment="prod",
        version="v2",
    )


def _signal(facet, status, *, now, expires=60, source="test", reason="OK"):
    return HealthSignal(
        component=_component(),
        facet=facet,
        status=status,
        source=source,
        observed_at=now,
        expires_at=now + timedelta(seconds=expires),
        reason_code=reason,
    )


def test_stale_liveness_is_unhealthy_not_healthy() -> None:
    observed = datetime(2026, 1, 1, tzinfo=UTC)
    snapshot = aggregate_health(
        _component(),
        [
            _signal(HealthFacet.LIVENESS, HealthStatus.HEALTHY, now=observed),
            _signal(HealthFacet.READINESS, HealthStatus.HEALTHY, now=observed),
            _signal(HealthFacet.REACHABILITY, HealthStatus.HEALTHY, now=observed),
        ],
        now=observed + timedelta(minutes=2),
    )
    assert snapshot.status is HealthStatus.UNHEALTHY
    assert snapshot.alive is False
    assert HealthFacet.LIVENESS in snapshot.stale_facets


def test_optional_degradation_keeps_component_routable() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    signals = [
        _signal(HealthFacet.LIVENESS, HealthStatus.HEALTHY, now=now),
        _signal(HealthFacet.READINESS, HealthStatus.HEALTHY, now=now),
        _signal(HealthFacet.REACHABILITY, HealthStatus.HEALTHY, now=now),
        _signal(
            HealthFacet.CACHE,
            HealthStatus.UNHEALTHY,
            now=now,
            reason="CACHE_UNAVAILABLE",
        ),
    ]
    snapshot = aggregate_health(_component(), signals, now=now)
    assert snapshot.status is HealthStatus.DEGRADED
    assert snapshot.serving_status is HealthStatus.HEALTHY
    assert snapshot.advisory_status is HealthStatus.UNHEALTHY
    assert snapshot.routable is True


def test_optional_dependency_degrades_advisory_not_serving_health() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    dependency = ComponentRef(
        component_id="optional-cache",
        kind=ComponentKind.DEPENDENCY,
        environment="prod",
    )
    parent = _component().model_copy(
        update={
            "dependencies": (
                HealthDependency(
                    component_id=dependency.component_id,
                    criticality=DependencyCriticality.OPTIONAL,
                ),
            )
        }
    )
    service = HealthService(
        InMemoryHealthStore(),
        expected_components=(parent, dependency),
        clock=lambda: now,
    )
    for facet in (
        HealthFacet.LIVENESS,
        HealthFacet.READINESS,
        HealthFacet.REACHABILITY,
    ):
        service.publish(
            HealthSignal(
                component=parent,
                facet=facet,
                status=HealthStatus.HEALTHY,
                source="runtime",
                observed_at=now,
                expires_at=now + timedelta(minutes=1),
            )
        )
    snapshot = service.snapshot(parent)
    assert snapshot.status is HealthStatus.DEGRADED
    assert snapshot.serving_status is HealthStatus.HEALTHY
    assert snapshot.advisory_status is HealthStatus.DEGRADED
    assert snapshot.routable is True
    assert service.gate(parent).status is HealthStatus.HEALTHY


def test_fleet_summary_separates_operational_and_serving_counts() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    service = HealthService(
        InMemoryHealthStore(),
        expected_components=(_component(),),
        clock=lambda: now,
    )
    for facet, status in (
        (HealthFacet.LIVENESS, HealthStatus.HEALTHY),
        (HealthFacet.READINESS, HealthStatus.HEALTHY),
        (HealthFacet.REACHABILITY, HealthStatus.HEALTHY),
        (HealthFacet.CACHE, HealthStatus.UNKNOWN),
    ):
        service.publish(_signal(facet, status, now=now))
    summary = service.summary(include_snapshots=True)
    assert summary.status is HealthStatus.DEGRADED
    assert summary.serving_status is HealthStatus.HEALTHY
    assert summary.counts[HealthStatus.DEGRADED] == 1
    assert summary.serving_counts[HealthStatus.HEALTHY] == 1
    assert summary.advisory_counts[HealthStatus.UNKNOWN] == 1


def test_gateway_target_can_be_healthy_from_reachability_evidence() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    component = ComponentRef(
        component_id="primary",
        kind=ComponentKind.GATEWAY_TARGET,
        environment="prod",
    )
    service = HealthService(
        InMemoryHealthStore(),
        expected_components=(component,),
        clock=lambda: now,
    )
    service.publish(
        HealthSignal(
            component=component,
            facet=HealthFacet.REACHABILITY,
            status=HealthStatus.HEALTHY,
            source="routing-passive",
            observed_at=now,
            expires_at=now + timedelta(minutes=1),
        )
    )
    assert service.gate(component).allowed is True


def test_unknown_expected_component_is_visible_and_blocked() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    service = HealthService(
        InMemoryHealthStore(),
        expected_components=(_component(),),
        clock=lambda: now,
    )
    summary = service.summary(include_snapshots=True)
    assert summary.total == 1
    assert summary.unknown == 1
    assert service.gate(_component()).allowed is False


def test_empty_fleet_is_unknown_not_healthy() -> None:
    summary = HealthService(InMemoryHealthStore()).summary()
    assert summary.status is HealthStatus.UNKNOWN
    assert summary.total == 0


def test_service_publishes_and_routes_healthy_component() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    events = []
    service = HealthService(
        InMemoryHealthStore(),
        expected_components=(_component(),),
        clock=lambda: now,
        event_hook=lambda name, fields: events.append((name, fields)),
        policy=HealthPolicy(allow_degraded_routing=False),
    )
    for facet in (
        HealthFacet.LIVENESS,
        HealthFacet.READINESS,
        HealthFacet.REACHABILITY,
    ):
        service.publish(_signal(facet, HealthStatus.HEALTHY, now=now))
    assert service.snapshot(_component()).status is HealthStatus.HEALTHY
    assert service.gate(_component()).allowed is True
    assert events[0][1]["component_id"] == _component().component_id


def test_runtime_health_contract_is_side_effect_free_and_reports_readiness() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    service = HealthService(
        InMemoryHealthStore(),
        expected_components=(_component(),),
        clock=lambda: now,
    )
    responder = RuntimeHealthResponder(
        _component(),
        service=service,
        readiness_checks=(("gateway", lambda: (False, "gateway unavailable")),),
        build_provider=lambda: {"git_sha": "abc"},
        clock=lambda: now,
    )
    response = responder()
    assert response["contract"] == "agentic.health.check@v1"
    assert response["alive"] is True
    assert response["ready"] is False
    assert response["build"] == {"git_sha": "abc"}
    assert service.snapshot(_component()).status is HealthStatus.UNHEALTHY


def test_runtime_heartbeat_starts_immediately_and_stops_cleanly() -> None:
    published = Event()
    calls = []

    def responder() -> None:
        calls.append("published")
        published.set()

    heartbeat = RuntimeHeartbeat(responder, interval_seconds=60)
    heartbeat.start()
    assert published.wait(timeout=1)
    assert heartbeat.running is True
    heartbeat.start()
    heartbeat.stop()
    assert heartbeat.running is False
    assert calls == ["published"]


def test_runtime_heartbeat_reports_sink_errors_without_stopping() -> None:
    observed = []

    def responder() -> None:
        raise RuntimeError("sink unavailable")

    heartbeat = RuntimeHeartbeat(
        responder,
        interval_seconds=60,
        error_hook=lambda exc: observed.append(type(exc).__name__),
    )
    heartbeat.publish_once()
    assert observed == ["RuntimeError"]


def test_reserved_payload_requires_exact_shape() -> None:
    assert HealthCheckRequest.from_payload(
        {"_agentic_health": {"version": "v1", "mode": "readiness"}}
    )
    assert HealthCheckRequest.from_payload({"application_id": "real-work"}) is None
    assert (
        HealthCheckRequest.from_payload(
            {"_agentic_health": {"version": "v1"}, "application_id": "mixed"}
        )
        is None
    )


def test_route_and_evaluation_adapters_preserve_owning_refs() -> None:
    class Target:
        name = "primary"
        region = "us-east-1"
        definition_version = "v2"
        registry_record = "example-agent-llm"
        gateway_target_ref = "gateway-target:model-primary@v1"
        ref = "route-target:primary@v2"

    component = component_from_route_target(Target(), environment="prod")
    signal = evaluation_signal(component, passed=False, source="agentcore-evaluation")
    assert component.kind is ComponentKind.GATEWAY_TARGET
    assert component.registry_ref == "example-agent-llm"
    assert signal.facet is HealthFacet.QUALITY
    assert signal.status is HealthStatus.UNHEALTHY


def test_dynamodb_item_converts_nested_float_to_decimal() -> None:
    from decimal import Decimal

    from agentic_harness.governance.health import DynamoDBHealthStore

    now = datetime(2026, 1, 1, tzinfo=UTC)
    item = DynamoDBHealthStore._item(
        _signal(HealthFacet.LATENCY, HealthStatus.HEALTHY, now=now).model_copy(
            update={"attributes": {"p99_ms": 12.5}}
        )
    )
    assert item["signal"]["attributes"]["p99_ms"] == Decimal("12.5")


def test_scope_is_part_of_component_identity_and_store_queries() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    first = _component().model_copy(
        update={
            "scope": HealthScope(
                application_id="app",
                tenant_ref="tenant-a",
                environment="prod",
                account_id="123456789012",
                region="us-west-2",
            )
        }
    )
    second = first.model_copy(
        update={"scope": first.scope.model_copy(update={"tenant_ref": "tenant-b"})}
    )
    store = InMemoryHealthStore()
    for component in (first, second):
        store.put(
            HealthSignal(
                component=component,
                facet=HealthFacet.LIVENESS,
                status=HealthStatus.HEALTHY,
                source="test",
                observed_at=now,
                expires_at=now + timedelta(minutes=1),
            )
        )
    assert first.key != second.key
    assert store.components(first.scope) == [first]
    assert store.components(second.scope) == [second]


def test_bootstrap_allows_unknown_target_only_until_deadline() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    component = ComponentRef(
        component_id="new-target",
        kind=ComponentKind.GATEWAY_TARGET,
        environment="prod",
        bootstrap_until=now + timedelta(minutes=5),
    )
    service = HealthService(
        InMemoryHealthStore(),
        expected_components=(component,),
        clock=lambda: now,
    )
    decision = service.gate(component)
    assert decision.allowed is True
    assert decision.bootstrap is True
    expired = HealthService(
        InMemoryHealthStore(),
        expected_components=(component,),
        clock=lambda: now + timedelta(minutes=6),
    ).gate(component)
    assert expired.allowed is False
    assert expired.bootstrap is False


def test_draining_is_alive_but_not_ready_or_routable() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    component = _component()
    snapshot = aggregate_health(
        component,
        [
            _signal(HealthFacet.LIVENESS, HealthStatus.HEALTHY, now=now),
            _signal(HealthFacet.READINESS, HealthStatus.DRAINING, now=now),
            _signal(HealthFacet.REACHABILITY, HealthStatus.HEALTHY, now=now),
        ],
        now=now,
    )
    assert snapshot.alive is True
    assert snapshot.ready is False
    assert snapshot.status is HealthStatus.DRAINING
    assert snapshot.routable is False


def test_durable_draining_signal_uses_readiness_without_claiming_liveness() -> None:
    signal = durable_signal(
        _component(),
        ready=False,
        backlog=2,
        facet=HealthFacet.READINESS,
        draining=True,
    )
    assert signal.producer_kind is HealthProducerKind.DURABLE
    assert signal.facet is HealthFacet.READINESS
    assert signal.status is HealthStatus.DRAINING
    assert signal.reason_code == "DURABLE_DRAINING"


def test_critical_dependency_dag_blocks_parent() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    dependency = ComponentRef(
        component_id="gateway",
        kind=ComponentKind.GATEWAY,
        environment="prod",
    )
    parent = _component().model_copy(
        update={
            "dependencies": (
                HealthDependency(
                    component_id="gateway",
                    criticality=DependencyCriticality.CRITICAL,
                ),
            )
        }
    )
    service = HealthService(
        InMemoryHealthStore(),
        expected_components=(parent, dependency),
        clock=lambda: now,
    )
    for facet in (
        HealthFacet.LIVENESS,
        HealthFacet.READINESS,
        HealthFacet.REACHABILITY,
    ):
        service.publish(_signal(facet, HealthStatus.HEALTHY, now=now))
    assert service.snapshot(parent).status is HealthStatus.UNHEALTHY
    assert "CRITICAL_DEPENDENCY_UNAVAILABLE" in service.snapshot(parent).reason_codes


def test_runtime_v2_reports_native_healthy_busy_without_losing_readiness() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    response = RuntimeHealthResponder(
        _component(),
        platform_version=RuntimePlatformVersion.V2,
        busy_provider=lambda: True,
        clock=lambda: now,
    )()
    assert response["status"] == "busy"
    assert response["ready"] is True
    assert response["native_ping_status"] == "HealthyBusy"
    assert response["platform_version"] == "V2"


def test_application_not_ready_does_not_invent_native_ping_status() -> None:
    response = RuntimeHealthResponder(
        _component(),
        readiness_checks=(("configuration", lambda: False),),
    )()
    assert response["ready"] is False
    assert response["status"] == "unhealthy"
    assert response["native_ping_status"] == "Healthy"


def test_producer_facet_contract_rejects_misclassified_finops_liveness() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    signal = HealthSignal(
        component=_component(),
        facet=HealthFacet.LIVENESS,
        status=HealthStatus.HEALTHY,
        producer_kind=HealthProducerKind.FINOPS,
        source="finops",
        observed_at=now,
        expires_at=now + timedelta(minutes=1),
    )
    with pytest.raises(ValueError, match="cannot publish"):
        HealthService(InMemoryHealthStore()).publish(signal)


def test_finops_health_is_advisory_not_liveness() -> None:
    signal = finops_advisory_signal(
        _component(),
        within_budget=False,
        utilization_percent=101.5,
    )
    assert signal.facet is HealthFacet.FINOPS
    assert signal.status is HealthStatus.DEGRADED


def test_agentcore_control_adapter_models_runtime_instances_independently_of_v2() -> None:
    @shaped("bedrock-agentcore-control")
    class Client:
        def get_agent_runtime(self, **kwargs):
            assert kwargs == {"agentRuntimeId": "runtime-1"}
            return {
                "status": "READY",
                "platformVersion": "V1",
                "capacityProviderConfiguration": {
                    "capacityProviderArn": "arn:aws:bedrock-agentcore:us-west-2:123:capacity-provider/cp"
                },
            }

    component = _component().model_copy(
        update={"scope": _component().scope.model_copy(update={"region": "us-west-2"})}
    )
    adapter = AgentCoreControlPlaneAdapter(
        Client(),
        runtime_instances_regions=frozenset({"us-west-2"}),
    )
    signal, metadata = adapter.runtime_with_metadata(
        component,
        runtime_id="runtime-1",
    )
    assert signal.facet is HealthFacet.PLATFORM
    assert signal.status is HealthStatus.HEALTHY
    assert metadata.platform_version is RuntimePlatformVersion.V1
    assert metadata.compute_type is RuntimeComputeType.INSTANCES
    assert metadata.capacity_provider_ref.endswith("/cp")
    assert signal.attributes["platform_version"] == "V1"


def test_agentcore_control_adapter_reads_optional_harness_and_capacity_status() -> None:
    @shaped("bedrock-agentcore-control")
    class Client:
        def get_harness(self, **kwargs):
            assert kwargs == {"harnessId": "harness-1", "harnessVersion": "3"}
            return {"harness": {"status": "READY"}}

        def get_harness_endpoint(self, **kwargs):
            assert kwargs == {"harnessId": "harness-1", "endpointName": "live"}
            return {"endpoint": {"status": "UPDATING"}}

        def get_capacity_provider(self, **kwargs):
            assert kwargs == {"capacityProviderId": "capacity-0001"}
            return {"status": "CREATE_FAILED"}

    adapter = AgentCoreControlPlaneAdapter(Client())
    assert adapter.harness(_component(), harness_id="harness-1", version="3").status is (
        HealthStatus.HEALTHY
    )
    assert (
        adapter.harness_endpoint(
            _component(),
            harness_id="harness-1",
            endpoint_name="live",
        ).status
        is HealthStatus.BUSY
    )
    assert (
        adapter.capacity_provider(
            _component(),
            capacity_provider_id="capacity-0001",
        ).status
        is HealthStatus.UNHEALTHY
    )


def test_aws_health_adapter_uses_exact_service_and_region_filter() -> None:
    calls = []

    @shaped("health")
    class Client:
        def describe_events(self, **kwargs):
            calls.append(kwargs)
            return {
                "events": [
                    {
                        "arn": "event",
                        "eventTypeCategory": "issue",
                        "eventScopeCode": "ACCOUNT_SPECIFIC",
                        "region": "us-west-2",
                    }
                ]
            }

        def describe_affected_entities(self, **kwargs):
            assert kwargs["filter"] == {"eventArns": ["event"]}
            return {
                "entities": [
                    {
                        "eventArn": "event",
                        "entityValue": "runtime-1",
                        "statusCode": "IMPAIRED",
                    }
                ]
            }

    scope = HealthScope(
        application_id="app",
        tenant_ref="system",
        environment="prod",
        account_id="123456789012",
        region="us-west-2",
    )
    signal = AwsHealthEventAdapter(Client()).service(
        service="BEDROCK_AGENTCORE",
        scope=scope,
    )
    assert calls[0]["filter"]["regions"] == ["us-west-2", "global"]
    assert calls[0]["filter"]["services"] == ["BEDROCK_AGENTCORE"]
    assert signal.status is HealthStatus.UNHEALTHY
    assert signal.attributes["impacted_entity_count"] == 1


def test_aws_health_public_and_scheduled_events_are_advisory() -> None:
    @shaped("health")
    class Client:
        def describe_events(self, **kwargs):
            return {
                "events": [
                    {
                        "arn": "public",
                        "eventTypeCategory": "issue",
                        "eventScopeCode": "PUBLIC",
                        "region": "global",
                    },
                    {
                        "arn": "scheduled",
                        "eventTypeCategory": "scheduledChange",
                        "eventScopeCode": "ACCOUNT_SPECIFIC",
                        "region": "us-west-2",
                    },
                ]
            }

        def describe_affected_entities(self, **kwargs):
            assert kwargs["filter"] == {"eventArns": ["scheduled"]}
            return {"entities": []}

    signal = AwsHealthEventAdapter(Client()).service(
        service="BEDROCK_AGENTCORE",
        scope=HealthScope(region="us-west-2"),
    )
    assert signal.status is HealthStatus.DEGRADED
    assert signal.reason_code == "AWS_HEALTH_EVENT_ADVISORY"
    assert signal.attributes["global_event_count"] == 1


def test_aws_health_counts_only_confirmed_impaired_entities() -> None:
    @shaped("health")
    class Client:
        def describe_events(self, **kwargs):
            return {
                "events": [
                    {
                        "arn": "event",
                        "eventTypeCategory": "issue",
                        "eventScopeCode": "ACCOUNT_SPECIFIC",
                        "region": "us-west-2",
                    }
                ]
            }

        def describe_affected_entities(self, **kwargs):
            return {
                "entities": [
                    {"eventArn": "event", "statusCode": status}
                    for status in (
                        "RESOLVED",
                        "PENDING",
                        "UNKNOWN",
                        "UNIMPAIRED",
                        "IMPAIRED",
                    )
                ]
            }

    signal = AwsHealthEventAdapter(Client()).service(
        service="BEDROCK_AGENTCORE",
        scope=HealthScope(region="us-west-2"),
    )
    assert signal.status is HealthStatus.UNHEALTHY
    assert signal.attributes["impacted_entity_count"] == 1


def test_aws_health_unavailable_is_unknown_after_endpoint_failover() -> None:
    class Unavailable(Exception):
        response = {"Error": {"Code": "SubscriptionRequiredException"}}

    @shaped("health")
    class Client:
        def describe_events(self, **kwargs):
            raise Unavailable()

    signal = AwsHealthEventAdapter(
        client_factory=lambda _region: Client(),
    ).service(
        service="BEDROCK_AGENTCORE",
        scope=HealthScope(region="us-west-2"),
    )
    assert signal.status is HealthStatus.UNKNOWN
    assert signal.reason_code == "AWS_HEALTH_UNAVAILABLE"
    assert signal.attributes["endpoint_attempt_count"] == 2


def test_synthetics_running_and_timeline_semantics_preserve_freshness() -> None:
    started = datetime(2026, 1, 1, tzinfo=UTC)
    running = canary_run_signal(
        _component(),
        {
            "Status": {"State": "RUNNING", "TestResult": "UNKNOWN"},
            "Timeline": {"Started": started},
        },
    )
    assert running.status is HealthStatus.BUSY
    assert running.observed_at == started
    passed = canary_run_signal(
        _component(),
        {
            "Status": {"State": "PASSED", "TestResult": "PASSED"},
            "Timeline": {"Completed": started},
        },
    )
    assert passed.status is HealthStatus.HEALTHY
    assert passed.expires_at == started + timedelta(minutes=5)
    unknown = canary_run_signal(
        _component(),
        {"Status": {"State": "PASSED", "TestResult": "UNKNOWN"}},
        observed_at=started,
    )
    assert unknown.status is HealthStatus.UNKNOWN


def test_agentcore_service_capacity_is_account_service_scoped() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    component = ComponentRef(
        component_id="agentcore-runtime-service",
        kind=ComponentKind.DEPENDENCY,
        scope=_component().scope,
    )
    sessions = agentcore_service_capacity_signal(
        component,
        active_sessions=900,
        session_quota=1_000,
        observed_at=now,
    )
    assert sessions.status is HealthStatus.DEGRADED
    assert sessions.facet is HealthFacet.SATURATION
    assert sessions.attributes["metric_scope"] == "account_region_service"
    with pytest.raises(ValueError, match="account/service-scoped"):
        agentcore_service_capacity_signal(
            _component(),
            active_sessions=1,
            session_quota=100,
            observed_at=now,
        )


def test_agentcore_runtime_observability_uses_provider_dimensions_and_rates() -> None:
    now = datetime(2026, 1, 1, 12, tzinfo=UTC)
    calls = []

    @shaped("cloudwatch")
    class Client:
        def get_metric_data(self, **kwargs):
            calls.append(kwargs)
            identifiers = {query["Id"] for query in kwargs["MetricDataQueries"]}
            if identifiers == {"cpu", "memory"}:
                return {
                    "MetricDataResults": [
                        {
                            "Id": "cpu",
                            "Timestamps": [
                                now - timedelta(minutes=30),
                                now - timedelta(minutes=1),
                            ],
                            "Values": [0.25, 0.25],
                            "StatusCode": "Complete",
                        },
                        {
                            "Id": "memory",
                            "Timestamps": [
                                now - timedelta(minutes=30),
                                now - timedelta(minutes=1),
                            ],
                            "Values": [1.0, 1.0],
                            "StatusCode": "Complete",
                        },
                    ]
                }
            assert identifiers == {"sessions"}
            return {
                "MetricDataResults": [
                    {
                        "Id": "sessions",
                        "Timestamps": [now - timedelta(minutes=1)],
                        "Values": [90],
                        "StatusCode": "Complete",
                    }
                ]
            }

    adapter = AgentCoreRuntimeObservabilityAdapter(
        Client(),
        lookback_seconds=3_600,
        ttl_seconds=3_900,
        clock=lambda: now,
    )
    runtime_arn = "arn:aws:bedrock-agentcore:us-west-2:123456789012:runtime/example-runtime"
    runtime_component = ComponentRef(
        component_id="example-runtime",
        kind=ComponentKind.RUNTIME,
        scope=_component().scope.model_copy(update={"region": "us-west-2"}),
        runtime_ref=runtime_arn,
    )
    usage = adapter.runtime_usage(runtime_component, runtime_arn=runtime_arn)
    assert usage.facet is HealthFacet.UTILIZATION
    assert usage.status is HealthStatus.UNKNOWN
    assert usage.reason_code == "RUNTIME_USAGE_RATE_ONLY"
    assert usage.attributes["cpu_vcpu_hours"] == 0.5
    assert usage.attributes["memory_gb_hours"] == 2.0
    assert usage.attributes["average_vcpu"] == 0.5
    assert usage.attributes["average_memory_gb"] == 2.0
    assert usage.attributes["saturation_known"] is False
    assert all("percent" not in key for key in usage.attributes)
    usage_dimensions = calls[0]["MetricDataQueries"][0]["MetricStat"]["Metric"]["Dimensions"]
    assert usage_dimensions == [
        {"Name": "Service", "Value": "AgentCore.Runtime"},
        {"Name": "Resource", "Value": runtime_arn},
    ]
    assert calls[0]["MetricDataQueries"][0]["MetricStat"]["Stat"] == "Sum"

    service_component = ComponentRef(
        component_id="agentcore-runtime-service",
        kind=ComponentKind.DEPENDENCY,
        scope=runtime_component.scope,
    )
    capacity = adapter.service_capacity(service_component, session_quota=100)
    assert capacity.status is HealthStatus.DEGRADED
    assert capacity.attributes["utilization_percent"] == 90
    session_query = calls[1]["MetricDataQueries"][0]
    assert session_query["MetricStat"]["Metric"]["Dimensions"] == [
        {"Name": "Service", "Value": "AgentCore.Runtime"}
    ]
    assert session_query["MetricStat"]["Stat"] == "Maximum"

    adapter.runtime_usage(
        runtime_component,
        runtime_arn=runtime_arn,
        endpoint_name="live",
    )
    endpoint_dimensions = calls[2]["MetricDataQueries"][0]["MetricStat"]["Metric"]["Dimensions"]
    assert endpoint_dimensions[-1] == {
        "Name": "Name",
        "Value": "example-runtime::live",
    }


def test_application_signals_slo_adapter_is_fail_closed_on_partial_data() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)

    @shaped("application-signals")
    class Client:
        def batch_get_service_level_objective_budget_report(self, **kwargs):
            assert kwargs == {"Timestamp": now, "SloIds": ["slo-a", "slo-b"]}
            return {
                "Reports": [{"BudgetStatus": "OK", "Attainment": 99.95}],
                "Errors": [{"SloId": "slo-b"}],
            }

    signal = ApplicationSignalsSloAdapter(Client(), clock=lambda: now).evaluate(
        _component(),
        slo_ids=("slo-a", "slo-b"),
    )
    assert signal.status is HealthStatus.UNKNOWN
    assert signal.reason_code == "SLO_INSUFFICIENT_DATA"
    assert signal.facet is HealthFacet.RELIABILITY


def test_application_signals_slo_adapter_enforces_current_api_batch_limit() -> None:
    with pytest.raises(ValueError, match="at most 50"):
        ApplicationSignalsSloAdapter(object()).evaluate(
            _component(),
            slo_ids=tuple(f"slo-{index}" for index in range(51)),
        )


def test_dynamodb_queries_paginate_without_scans() -> None:
    from agentic_harness.governance.health import DynamoDBHealthStore

    now = datetime(2026, 1, 1, tzinfo=UTC)
    first = _signal(
        HealthFacet.LIVENESS,
        HealthStatus.HEALTHY,
        now=now,
        source="first",
    )
    second = _signal(
        HealthFacet.READINESS,
        HealthStatus.HEALTHY,
        now=now,
        source="second",
    )

    class Table:
        def __init__(self):
            self.calls = []
            self.responses = [
                {
                    "Items": [DynamoDBHealthStore._item(first)],
                    "LastEvaluatedKey": {"scope_key": "next", "record_key": "next"},
                },
                {"Items": [DynamoDBHealthStore._item(second)]},
            ]

        def query(self, **kwargs):
            self.calls.append(kwargs)
            return self.responses.pop(0)

    table = Table()

    class Resource:
        def Table(self, name):  # noqa: N802 - boto3 resource API
            assert name == "health"
            return table

    store = DynamoDBHealthStore("health", resource=Resource())
    assert {item.source for item in store.signals(_component())} == {"first", "second"}
    assert len(table.calls) == 2
    assert table.calls[0]["FilterExpression"] == "expires_epoch > :now"
    assert isinstance(table.calls[0]["ExpressionAttributeValues"][":now"], int)
    assert "ExclusiveStartKey" not in table.calls[0]
    assert table.calls[1]["ExclusiveStartKey"] == {
        "scope_key": "next",
        "record_key": "next",
    }


def test_candidate_promotion_gate_is_exact_and_fail_closed() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    first = _component()
    second = first.model_copy(update={"component_id": "quality"})
    service = HealthService(
        InMemoryHealthStore(),
        expected_components=(first, second),
        clock=lambda: now,
    )
    for facet in (
        HealthFacet.LIVENESS,
        HealthFacet.READINESS,
        HealthFacet.REACHABILITY,
    ):
        service.publish(_signal(facet, HealthStatus.HEALTHY, now=now))
    decision = service.promotion_gate((first, second), scope=first.scope)
    assert decision.allowed is False
    assert decision.blocked_refs == ("agent:quality@v2",)


def test_candidate_promotion_gate_rejects_absent_or_mismatched_version_evidence() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    deployed = _component().model_copy(
        update={
            "version": "revision-2",
            "desired_version": "revision-2",
        }
    )
    old = deployed.model_copy(update={"version": "revision-1", "desired_version": None})
    store = InMemoryHealthStore()
    service = HealthService(
        store,
        expected_components=(deployed,),
        clock=lambda: now,
    )
    for facet in (HealthFacet.LIVENESS, HealthFacet.READINESS):
        service.publish(
            _signal(facet, HealthStatus.HEALTHY, now=now).model_copy(update={"component": old})
        )
    service.publish(
        _signal(HealthFacet.REACHABILITY, HealthStatus.HEALTHY, now=now).model_copy(
            update={
                "component": deployed.model_copy(update={"version": None, "desired_version": None})
            }
        )
    )

    mismatched = service.promotion_gate((deployed,), scope=deployed.scope)
    absent = service.promotion_gate(
        (deployed.model_copy(update={"version": None, "desired_version": None}),),
        scope=deployed.scope,
    )

    assert mismatched.allowed is False
    assert mismatched.blocked_refs == ("agent:eligibility-assessment@revision-2",)
    assert absent.allowed is False
    assert absent.blocked_refs == ("agent:eligibility-assessment",)


def test_candidate_promotion_gate_accepts_exact_runtime_revision_with_path_probe() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    deployed = _component().model_copy(
        update={
            "version": "revision-2",
            "desired_version": "revision-2",
        }
    )
    service = HealthService(
        InMemoryHealthStore(),
        expected_components=(deployed,),
        clock=lambda: now,
    )
    for facet in (HealthFacet.LIVENESS, HealthFacet.READINESS):
        service.publish(
            _signal(facet, HealthStatus.HEALTHY, now=now).model_copy(update={"component": deployed})
        )
    service.publish(
        _signal(HealthFacet.REACHABILITY, HealthStatus.HEALTHY, now=now).model_copy(
            update={
                "component": deployed.model_copy(update={"version": None, "desired_version": None})
            }
        )
    )

    decision = service.promotion_gate((deployed,), scope=deployed.scope)

    assert decision.allowed is True
    assert decision.candidate_refs == ("agent:eligibility-assessment@revision-2",)


def test_unexpected_cloudtrail_mutation_is_governance_not_liveness() -> None:
    signal = cloudtrail_governance_signal(
        _component(),
        expected=False,
        event_name="DeleteAgentRuntime",
    )
    assert signal.producer_kind is HealthProducerKind.CLOUDTRAIL
    assert signal.facet is HealthFacet.GOVERNANCE
    assert signal.status is HealthStatus.UNHEALTHY
