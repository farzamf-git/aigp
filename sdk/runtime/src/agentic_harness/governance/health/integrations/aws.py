"""Current-GA AWS health adapters with optional SDK dependencies."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from agentic_harness.governance.health.contracts import (
    ComponentKind,
    ComponentRef,
    HealthFacet,
    HealthProducerKind,
    HealthScope,
    HealthSignal,
    HealthStatus,
    RuntimeComputeType,
    RuntimePlatformMetadata,
    RuntimePlatformVersion,
)

_READY = frozenset({"READY"})
_IN_PROGRESS = frozenset({"CREATING", "UPDATING"})
_FAILED = frozenset(
    {
        "CREATE_FAILED",
        "UPDATE_FAILED",
        "DELETE_FAILED",
        "DELETING",
        "INACTIVE",
        "FAILED",
    }
)
_RUNTIME_V2_REGIONS = frozenset(
    {
        "ap-northeast-1",
        "eu-west-1",
        "us-east-1",
        "us-east-2",
        "us-west-2",
    }
)
_AWS_HEALTH_ENDPOINT_REGIONS = ("us-east-1", "us-east-2")
_AWS_HEALTH_UNAVAILABLE_CODES = frozenset(
    {
        "AccessDeniedException",
        "AuthorizationError",
        "SubscriptionRequiredException",
        "UnsupportedOperation",
    }
)
_AGENTCORE_METRIC_NAMESPACE = "AWS/Bedrock-AgentCore"
_AGENTCORE_RUNTIME_SERVICE = "AgentCore.Runtime"
_AGENTCORE_SERVICE_QUOTAS_CODE = "bedrock-agentcore"
_AGENTCORE_ACTIVE_SESSION_QUOTA_CODE = "L-3E5722B2"
_AGENTCORE_ACTIVE_SESSION_QUOTA_NAME = "Active Session Workloads per Account"
_RUNTIME_USAGE_METRICS = {
    "cpu": "CPUUsed-vCPUHours",
    "memory": "MemoryUsed-GBHours",
}


@dataclass(frozen=True, slots=True)
class AgentCoreSessionQuotaResolution:
    """Observable result of resolving AgentCore active-session capacity."""

    value: float
    source: str
    region: str
    quota_code: str = _AGENTCORE_ACTIVE_SESSION_QUOTA_CODE
    quota_name: str = _AGENTCORE_ACTIVE_SESSION_QUOTA_NAME
    detail: str | None = None

    def __post_init__(self) -> None:
        if self.value <= 0 or not math.isfinite(self.value):
            raise ValueError("AgentCore active-session quota must be positive and finite")
        if self.source not in {
            "config_override",
            "service_quotas",
            "aws_default_service_quota",
        }:
            raise ValueError("unsupported AgentCore active-session quota source")
        if not self.region:
            raise ValueError("AgentCore active-session quota resolution requires a Region")


def resolve_agentcore_active_session_quota(
    client: Any,
    *,
    region: str,
    override: float | None = None,
) -> AgentCoreSessionQuotaResolution:
    """Resolve applied AgentCore session capacity without silently disabling it.

    The exact current quota code is attempted first. If the account has no
    applied override, AWS can omit it from account quota listings, so the exact
    AWS default-quota API is the second source. Resolution fails closed if
    neither API returns a positive value.
    """

    if not region:
        raise ValueError("AgentCore active-session quota resolution requires a Region")
    if override is not None:
        return AgentCoreSessionQuotaResolution(
            value=float(override),
            source="config_override",
            region=region,
            detail="explicit application configuration",
        )

    failures: list[str] = []
    try:
        response = client.get_service_quota(
            ServiceCode=_AGENTCORE_SERVICE_QUOTAS_CODE,
            QuotaCode=_AGENTCORE_ACTIVE_SESSION_QUOTA_CODE,
        )
        resolved = _agentcore_quota_from_record(response.get("Quota"), region=region)
        if resolved is not None:
            return resolved
        failures.append("exact quota response was absent or non-positive")
    except Exception as exc:  # noqa: BLE001 - SDK clients expose generated exceptions
        failures.append(_quota_resolution_failure("get_service_quota", exc))

    try:
        response = client.get_aws_default_service_quota(
            ServiceCode=_AGENTCORE_SERVICE_QUOTAS_CODE,
            QuotaCode=_AGENTCORE_ACTIVE_SESSION_QUOTA_CODE,
        )
        resolved = _agentcore_quota_from_record(
            response.get("Quota"),
            region=region,
            source="aws_default_service_quota",
        )
        if resolved is not None:
            return resolved
        failures.append("AWS default quota response was absent or non-positive")
    except Exception as exc:  # noqa: BLE001 - SDK clients expose generated exceptions
        failures.append(_quota_resolution_failure("get_aws_default_service_quota", exc))

    detail = "; ".join(failures)
    raise RuntimeError(
        f"unable to resolve AgentCore active-session quota from Service Quotas: {detail}"
    )


def _agentcore_quota_from_record(
    quota: Any,
    *,
    region: str,
    source: str = "service_quotas",
) -> AgentCoreSessionQuotaResolution | None:
    if not isinstance(quota, dict):
        return None
    try:
        value = float(quota.get("Value"))
    except (TypeError, ValueError):
        return None
    if value <= 0 or not math.isfinite(value):
        return None
    return AgentCoreSessionQuotaResolution(
        value=value,
        source=source,
        region=region,
        quota_code=str(quota.get("QuotaCode") or _AGENTCORE_ACTIVE_SESSION_QUOTA_CODE),
        quota_name=str(quota.get("QuotaName") or _AGENTCORE_ACTIVE_SESSION_QUOTA_NAME),
        detail=(
            "AWS default account/Region quota"
            if source == "aws_default_service_quota"
            else "applied account/Region quota"
        ),
    )


def _quota_resolution_failure(operation: str, exc: Exception) -> str:
    code = _aws_error_code(exc)
    suffix = f" ({code})" if code else f" ({type(exc).__name__})"
    return f"{operation} failed{suffix}"


def _runtime_endpoint_dimension(runtime_arn: str, endpoint_name: str) -> str:
    """Render AgentCore's documented ``AgentName::EndpointName`` dimension."""

    resource_name = runtime_arn.rstrip("/").rsplit("/", 1)[-1]
    if not resource_name or "::" in endpoint_name:
        raise ValueError("runtime ARN and endpoint name must identify one endpoint")
    return f"{resource_name}::{endpoint_name}"


def _control_status(value: str | None) -> tuple[HealthStatus, str]:
    status = str(value or "UNKNOWN").upper()
    if status in _READY:
        return HealthStatus.HEALTHY, "OK"
    if status in _IN_PROGRESS:
        return HealthStatus.BUSY, f"CONTROL_{status}"
    if status in _FAILED:
        return HealthStatus.UNHEALTHY, f"CONTROL_{status}"
    return HealthStatus.UNKNOWN, f"CONTROL_{status}"


def validate_agentcore_runtime_region(
    *,
    region: str,
    platform_version: RuntimePlatformVersion,
    compute_type: RuntimeComputeType,
    runtime_v2_regions: frozenset[str] = _RUNTIME_V2_REGIONS,
    runtime_instances_regions: frozenset[str] | None = None,
) -> None:
    """Fail closed when an optional AgentCore capability is not verified.

    Runtime platform and compute type are independent provider dimensions.
    Runtime Instances are selected by ``capacityProviderConfiguration`` and
    therefore require only an application-reviewed Instances Region. Runtime
    V2 keeps its own Region validation regardless of compute type.
    """

    if platform_version is RuntimePlatformVersion.V2 and region not in runtime_v2_regions:
        raise ValueError(f"AgentCore Runtime V2 is not verified in Region {region!r}")
    if compute_type is RuntimeComputeType.INSTANCES:
        if runtime_instances_regions is None:
            raise ValueError(
                "Runtime Instances requires an application-supplied verified Region allowlist"
            )
        if region not in runtime_instances_regions:
            raise ValueError(f"Runtime Instances is not verified in Region {region!r}")


class AgentCoreControlPlaneAdapter:
    """Read exact Runtime, Harness, endpoint, and capacity-provider status.

    Control-plane ``READY`` is platform readiness, not process liveness. Runtime
    liveness still comes from the official ``/ping`` contract; application
    readiness comes from a side-effect-free invocation contract.
    """

    def __init__(
        self,
        client: Any,
        *,
        ttl_seconds: int = 120,
        runtime_v2_regions: frozenset[str] = _RUNTIME_V2_REGIONS,
        runtime_instances_regions: frozenset[str] | None = None,
        clock=None,
    ) -> None:
        self._client = client
        self._ttl_seconds = ttl_seconds
        self._runtime_v2_regions = runtime_v2_regions
        self._runtime_instances_regions = runtime_instances_regions
        self._clock = clock or (lambda: datetime.now(UTC))

    def runtime(
        self,
        component: ComponentRef,
        *,
        runtime_id: str,
        version: str | None = None,
    ) -> tuple[HealthSignal, RuntimePlatformVersion, RuntimeComputeType]:
        signal, metadata = self.runtime_with_metadata(
            component,
            runtime_id=runtime_id,
            version=version,
        )
        return signal, metadata.platform_version, metadata.compute_type

    def runtime_with_metadata(
        self,
        component: ComponentRef,
        *,
        runtime_id: str,
        version: str | None = None,
    ) -> tuple[HealthSignal, RuntimePlatformMetadata]:
        """Read control status and return metadata verified against feature Regions."""

        kwargs = {"agentRuntimeId": runtime_id}
        if version:
            kwargs["agentRuntimeVersion"] = version
        response = self._client.get_agent_runtime(**kwargs)
        platform = RuntimePlatformVersion(str(response.get("platformVersion") or "V1"))
        capacity = response.get("capacityProviderConfiguration") or {}
        compute = RuntimeComputeType.INSTANCES if capacity else RuntimeComputeType.MICROVM
        validate_agentcore_runtime_region(
            region=component.region,
            platform_version=platform,
            compute_type=compute,
            runtime_v2_regions=self._runtime_v2_regions,
            runtime_instances_regions=self._runtime_instances_regions,
        )
        capacity_ref = capacity.get("capacityProviderArn") or capacity.get("capacityProviderId")
        metadata = RuntimePlatformMetadata(
            runtime_id=runtime_id,
            region=component.region,
            platform_version=platform,
            compute_type=compute,
            capacity_provider_ref=str(capacity_ref) if capacity_ref else None,
        )
        return (
            self._signal(
                component,
                response.get("status"),
                source="agentcore-runtime",
                attributes={
                    "platform_version": platform.value,
                    "compute_type": compute.value,
                    "capacity_provider_configured": capacity_ref is not None,
                },
            ),
            metadata,
        )

    def runtime_endpoint(
        self,
        component: ComponentRef,
        *,
        runtime_id: str,
        endpoint_name: str,
    ) -> HealthSignal:
        response = self._client.get_agent_runtime_endpoint(
            agentRuntimeId=runtime_id,
            endpointName=endpoint_name,
        )
        return self._signal(
            component,
            response.get("status"),
            source="agentcore-runtime-endpoint",
        )

    def harness(
        self,
        component: ComponentRef,
        *,
        harness_id: str,
        version: str | None = None,
    ) -> HealthSignal:
        kwargs = {"harnessId": harness_id}
        if version:
            kwargs["harnessVersion"] = version
        response = self._client.get_harness(**kwargs).get("harness", {})
        return self._signal(component, response.get("status"), source="agentcore-harness")

    def harness_endpoint(
        self,
        component: ComponentRef,
        *,
        harness_id: str,
        endpoint_name: str,
    ) -> HealthSignal:
        response = self._client.get_harness_endpoint(
            harnessId=harness_id,
            endpointName=endpoint_name,
        ).get("endpoint", {})
        return self._signal(
            component,
            response.get("status"),
            source="agentcore-harness-endpoint",
        )

    def capacity_provider(
        self,
        component: ComponentRef,
        *,
        capacity_provider_id: str,
    ) -> HealthSignal:
        response = self._client.get_capacity_provider(capacityProviderId=capacity_provider_id)
        return self._signal(
            component,
            response.get("status"),
            source="agentcore-capacity-provider",
        )

    def _signal(
        self,
        component: ComponentRef,
        status: str | None,
        *,
        source: str,
        attributes: dict[str, str | int | float | bool] | None = None,
    ) -> HealthSignal:
        now = self._clock()
        mapped, reason = _control_status(status)
        return HealthSignal(
            component=component,
            facet=HealthFacet.PLATFORM,
            status=mapped,
            producer_kind=HealthProducerKind.AGENTCORE_CONTROL,
            source=source,
            observed_at=now,
            expires_at=now + timedelta(seconds=self._ttl_seconds),
            reason_code=reason,
            attributes=attributes or {},
        )


class AwsHealthEventAdapter:
    """Map global and regional AWS Health events into dependency evidence."""

    def __init__(
        self,
        client: Any | None = None,
        *,
        client_factory: Callable[[str], Any] | None = None,
        endpoint_regions: tuple[str, ...] = _AWS_HEALTH_ENDPOINT_REGIONS,
        ttl_seconds: int = 900,
        clock=None,
    ) -> None:
        if client is not None and client_factory is not None:
            raise ValueError("provide either an AWS Health client or client_factory")
        if client is not None:
            client_region = getattr(getattr(client, "meta", None), "region_name", None)
            if client_region and client_region not in _AWS_HEALTH_ENDPOINT_REGIONS:
                raise ValueError("AWS Health clients must use the us-east-1 or us-east-2 endpoint")
            self._clients = (client,)
        else:
            if client_factory is None:
                import boto3

                def client_factory(region: str) -> Any:
                    return boto3.client("health", region_name=region)

            self._clients = tuple(client_factory(region) for region in endpoint_regions)
        if not self._clients:
            raise ValueError("at least one AWS Health endpoint is required")
        self._ttl_seconds = ttl_seconds
        self._clock = clock or (lambda: datetime.now(UTC))

    def service(
        self,
        *,
        service: str,
        scope: HealthScope,
        component_id: str | None = None,
    ) -> HealthSignal:
        request: dict[str, Any] = {
            "filter": {
                "services": [service],
                "eventStatusCodes": ["open", "upcoming"],
                "regions": list(dict.fromkeys((scope.region, "global"))),
            },
            "maxResults": 100,
        }
        client = None
        events: list[dict[str, Any]] | None = None
        entity_counts: dict[str, int] = {}
        unavailable_codes: list[str] = []
        for candidate in self._clients:
            try:
                candidate_events = self._describe_events(candidate, request)
                candidate_entity_counts = self._affected_entity_counts(
                    candidate,
                    candidate_events,
                )
                events = candidate_events
                entity_counts = candidate_entity_counts
                client = candidate
                break
            except Exception as exc:  # noqa: BLE001 - mapped to UNKNOWN below.
                code = _aws_error_code(exc)
                if code not in _AWS_HEALTH_UNAVAILABLE_CODES and not _is_endpoint_error(exc):
                    raise
                unavailable_codes.append(code or type(exc).__name__)
        now = self._clock()
        component = ComponentRef(
            component_id=component_id or f"aws-{service.lower()}",
            kind=ComponentKind.DEPENDENCY,
            scope=scope,
        )
        if events is None or client is None:
            return HealthSignal(
                component=component,
                facet=HealthFacet.DEPENDENCIES,
                status=HealthStatus.UNKNOWN,
                producer_kind=HealthProducerKind.AWS_HEALTH,
                source="aws-health",
                observed_at=now,
                expires_at=now + timedelta(seconds=self._ttl_seconds),
                reason_code="AWS_HEALTH_UNAVAILABLE",
                attributes={
                    "endpoint_attempt_count": len(self._clients),
                    "unavailable_endpoint_count": len(unavailable_codes),
                },
            )

        statuses: list[HealthStatus] = []
        categories: dict[str, int] = {}
        global_count = public_count = impacted_count = 0
        for event in events:
            category = str(event.get("eventTypeCategory") or "unknown")
            categories[category] = categories.get(category, 0) + 1
            scope_code = str(event.get("eventScopeCode") or "UNKNOWN").upper()
            event_region = str(event.get("region") or "")
            if event_region == "global":
                global_count += 1
            if scope_code == "PUBLIC":
                public_count += 1
            affected = entity_counts.get(str(event.get("arn") or ""), 0)
            impacted_count += affected
            statuses.append(
                _aws_health_event_status(
                    category=category,
                    scope_code=scope_code,
                    affected_entities=affected,
                )
            )
        status = _worst_health_status(statuses) if statuses else HealthStatus.HEALTHY
        reason = {
            HealthStatus.HEALTHY: "OK",
            HealthStatus.DEGRADED: "AWS_HEALTH_EVENT_ADVISORY",
            HealthStatus.UNHEALTHY: "AWS_HEALTH_ENTITY_IMPAIRED",
            HealthStatus.UNKNOWN: "AWS_HEALTH_EVENT_SCOPE_UNKNOWN",
        }.get(status, "AWS_HEALTH_EVENT_ADVISORY")
        return HealthSignal(
            component=component,
            facet=HealthFacet.DEPENDENCIES,
            status=status,
            producer_kind=HealthProducerKind.AWS_HEALTH,
            source="aws-health",
            observed_at=now,
            expires_at=now + timedelta(seconds=self._ttl_seconds),
            reason_code=reason,
            attributes={
                "open_event_count": len(events),
                "global_event_count": global_count,
                "public_event_count": public_count,
                "impacted_entity_count": impacted_count,
                "issue_event_count": categories.get("issue", 0),
                "scheduled_event_count": categories.get("scheduledChange", 0),
            },
        )

    @staticmethod
    def _describe_events(client: Any, request: dict[str, Any]) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        if (
            hasattr(client, "can_paginate")
            and client.can_paginate("describe_events")
            and hasattr(client, "get_paginator")
        ):
            for page in client.get_paginator("describe_events").paginate(**request):
                events.extend(page.get("events", []))
                if len(events) >= 1_000:
                    return events[:1_000]
            return events
        token = None
        while True:
            response = client.describe_events(
                **request,
                **({"nextToken": token} if token else {}),
            )
            events.extend(response.get("events", []))
            token = response.get("nextToken")
            if not token or len(events) >= 1_000:
                return events[:1_000]

    @staticmethod
    def _affected_entity_counts(
        client: Any,
        events: list[dict[str, Any]],
    ) -> dict[str, int]:
        account_event_arns = [
            str(event["arn"])
            for event in events
            if event.get("arn")
            and str(event.get("eventScopeCode") or "").upper() == "ACCOUNT_SPECIFIC"
        ]
        counts: dict[str, int] = {}
        for batch in _chunks(account_event_arns, 10):
            token = None
            while True:
                response = client.describe_affected_entities(
                    filter={"eventArns": list(batch)},
                    maxResults=100,
                    **({"nextToken": token} if token else {}),
                )
                for entity in response.get("entities", []):
                    if str(entity.get("statusCode") or "UNKNOWN").upper() != "IMPAIRED":
                        continue
                    event_arn = str(entity.get("eventArn") or "")
                    counts[event_arn] = counts.get(event_arn, 0) + 1
                token = response.get("nextToken")
                if not token:
                    break
        return counts


class ApplicationSignalsSloAdapter:
    """Translate current Application Signals SLO budget reports into health."""

    def __init__(self, client: Any, *, ttl_seconds: int = 300, clock=None) -> None:
        self._client = client
        self._ttl_seconds = ttl_seconds
        self._clock = clock or (lambda: datetime.now(UTC))

    def evaluate(
        self,
        component: ComponentRef,
        *,
        slo_ids: tuple[str, ...],
    ) -> HealthSignal:
        if not slo_ids:
            raise ValueError("at least one exact Application Signals SLO id is required")
        if len(slo_ids) > 50:
            raise ValueError("Application Signals accepts at most 50 SLO ids per report")
        now = self._clock()
        response = self._client.batch_get_service_level_objective_budget_report(
            Timestamp=now,
            SloIds=list(slo_ids),
        )
        reports = response.get("Reports", [])
        errors = response.get("Errors", [])
        statuses = {str(item.get("BudgetStatus") or "INSUFFICIENT_DATA") for item in reports}
        if errors or "INSUFFICIENT_DATA" in statuses or len(reports) != len(slo_ids):
            status, reason = HealthStatus.UNKNOWN, "SLO_INSUFFICIENT_DATA"
        elif "BREACHED" in statuses:
            status, reason = HealthStatus.UNHEALTHY, "SLO_BUDGET_BREACHED"
        elif "WARNING" in statuses:
            status, reason = HealthStatus.DEGRADED, "SLO_BUDGET_WARNING"
        else:
            status, reason = HealthStatus.HEALTHY, "OK"
        attainments = [
            float(item["Attainment"]) for item in reports if item.get("Attainment") is not None
        ]
        attributes: dict[str, str | int | float | bool] = {
            "slo_count": len(slo_ids),
            "error_count": len(errors),
        }
        if attainments:
            attributes["minimum_attainment"] = round(min(attainments), 4)
        return HealthSignal(
            component=component,
            facet=HealthFacet.RELIABILITY,
            status=status,
            producer_kind=HealthProducerKind.AWS_OBSERVABILITY,
            source="cloudwatch-application-signals",
            observed_at=now,
            expires_at=now + timedelta(seconds=self._ttl_seconds),
            reason_code=reason,
            attributes=attributes,
        )


def canary_run_signal(
    component: ComponentRef,
    run: dict[str, Any],
    *,
    ttl_seconds: int = 300,
    observed_at: datetime | None = None,
) -> HealthSignal:
    """Translate one CloudWatch Synthetics run; resource creation stays Deployment-owned."""

    status_block = run.get("Status", {})
    timeline = run.get("Timeline", {})
    state = str(status_block.get("State") or "UNKNOWN").upper()
    test_result = str(status_block.get("TestResult") or "UNKNOWN").upper()
    timeline_at = timeline.get("Completed") or timeline.get("Started")
    now = timeline_at if isinstance(timeline_at, datetime) else observed_at
    if now is None:
        now = datetime.now(UTC)
        mapped, reason = HealthStatus.UNKNOWN, "CANARY_TIMELINE_MISSING"
    elif state == "RUNNING":
        mapped, reason = HealthStatus.BUSY, "CANARY_RUNNING"
    elif state == "FAILED" or test_result == "FAILED":
        mapped, reason = HealthStatus.UNHEALTHY, "CANARY_FAILED"
    elif state == "PASSED" and test_result == "PASSED":
        mapped, reason = HealthStatus.HEALTHY, "OK"
    else:
        mapped, reason = HealthStatus.UNKNOWN, f"CANARY_{state}_{test_result}"[:128]
    return HealthSignal(
        component=component,
        facet=HealthFacet.REACHABILITY,
        status=mapped,
        producer_kind=HealthProducerKind.AWS_OBSERVABILITY,
        source="cloudwatch-synthetics",
        observed_at=now,
        expires_at=now + timedelta(seconds=ttl_seconds),
        reason_code=reason,
        attributes={"state": state, "test_result": test_result},
    )


def agentcore_service_capacity_signal(
    component: ComponentRef,
    *,
    active_sessions: float,
    session_quota: float,
    warning_ratio: float = 0.8,
    ttl_seconds: int = 180,
    observed_at: datetime | None = None,
) -> HealthSignal:
    """Translate account/Region/service session pressure into saturation evidence."""

    if component.kind is not ComponentKind.DEPENDENCY:
        raise ValueError(
            "ActiveSessionCount is account/service-scoped and requires a dependency component"
        )
    if session_quota <= 0:
        raise ValueError("session_quota must be positive")
    if not 0 < warning_ratio < 1:
        raise ValueError("warning_ratio must be between zero and one")
    now = observed_at or datetime.now(UTC)
    utilization = max(0.0, float(active_sessions)) / float(session_quota)
    if utilization >= 1:
        status, reason = HealthStatus.BUSY, "RUNTIME_SESSION_QUOTA_REACHED"
    elif utilization >= warning_ratio:
        status, reason = HealthStatus.DEGRADED, "RUNTIME_SESSION_SATURATION"
    else:
        status, reason = HealthStatus.HEALTHY, "OK"
    return HealthSignal(
        component=component,
        facet=HealthFacet.SATURATION,
        status=status,
        producer_kind=HealthProducerKind.AWS_OBSERVABILITY,
        source="cloudwatch-agentcore-runtime",
        observed_at=now,
        expires_at=now + timedelta(seconds=ttl_seconds),
        reason_code=reason,
        attributes={
            "active_sessions": round(float(active_sessions), 2),
            "session_quota": round(float(session_quota), 2),
            "utilization_percent": round(utilization * 100, 2),
            "metric_scope": "account_region_service",
            "service": _AGENTCORE_RUNTIME_SERVICE,
        },
    )


class AgentCoreRuntimeObservabilityAdapter:
    """Read provider-defined AgentCore Runtime metrics from CloudWatch.

    ``CPUUsed-vCPUHours`` and ``MemoryUsed-GBHours`` are consumption metrics,
    not utilization percentages. Without a documented capacity denominator,
    this adapter reports bounded window totals and average rates as
    ``UTILIZATION`` evidence with ``UNKNOWN`` health status. Account-level
    ``ActiveSessionCount`` is the only native session-capacity gauge and is
    classified as ``SATURATION`` only when the application supplies its exact
    service quota.
    """

    def __init__(
        self,
        client: Any,
        *,
        period_seconds: int = 60,
        lookback_seconds: int = 3_900,
        ttl_seconds: int = 3_900,
        clock=None,
    ) -> None:
        if period_seconds < 60 or period_seconds % 60:
            raise ValueError("AgentCore metric period must be a multiple of 60 seconds")
        if lookback_seconds < period_seconds:
            raise ValueError("metric lookback must be at least one period")
        if ttl_seconds <= 0:
            raise ValueError("metric evidence TTL must be positive")
        self._client = client
        self._period_seconds = period_seconds
        self._lookback_seconds = lookback_seconds
        self._ttl_seconds = ttl_seconds
        self._clock = clock or (lambda: datetime.now(UTC))

    def runtime_usage(
        self,
        component: ComponentRef,
        *,
        runtime_arn: str,
        endpoint_name: str | None = None,
    ) -> HealthSignal:
        """Return non-fabricated Runtime resource or endpoint usage evidence."""

        if component.kind not in {ComponentKind.RUNTIME, ComponentKind.RUNTIME_INSTANCE}:
            raise ValueError("runtime usage requires a runtime component")
        if not runtime_arn:
            raise ValueError("runtime_arn is required")
        dimensions = [
            {"Name": "Service", "Value": _AGENTCORE_RUNTIME_SERVICE},
            {"Name": "Resource", "Value": runtime_arn},
        ]
        metric_scope = "runtime"
        if endpoint_name:
            dimensions.append(
                {
                    "Name": "Name",
                    "Value": _runtime_endpoint_dimension(runtime_arn, endpoint_name),
                }
            )
            metric_scope = "endpoint"
        now = self._clock()
        results = self._metric_data(
            metric_names=_RUNTIME_USAGE_METRICS,
            dimensions=dimensions,
            statistic="Sum",
            start_time=now - timedelta(seconds=self._lookback_seconds),
            end_time=now,
        )
        cpu = results["cpu"]
        memory = results["memory"]
        timestamps = [timestamp for points in (cpu, memory) for timestamp, _ in points]
        if not timestamps:
            return HealthSignal(
                component=component,
                facet=HealthFacet.UTILIZATION,
                status=HealthStatus.UNKNOWN,
                producer_kind=HealthProducerKind.AWS_OBSERVABILITY,
                source="cloudwatch-agentcore-runtime-usage",
                observed_at=now,
                expires_at=now + timedelta(seconds=self._ttl_seconds),
                reason_code="RUNTIME_USAGE_DATA_MISSING",
                attributes={
                    "metric_scope": metric_scope,
                    "service": _AGENTCORE_RUNTIME_SERVICE,
                    "window_seconds": self._lookback_seconds,
                    "saturation_known": False,
                },
            )

        observed_at = max(timestamps)
        window_hours = self._lookback_seconds / 3_600
        cpu_hours = sum(value for _, value in cpu)
        memory_hours = sum(value for _, value in memory)
        attributes: dict[str, str | int | float | bool] = {
            "metric_scope": metric_scope,
            "service": _AGENTCORE_RUNTIME_SERVICE,
            "window_seconds": self._lookback_seconds,
            "datapoint_count": len(cpu) + len(memory),
            "data_delay_seconds": max(0, int((now - observed_at).total_seconds())),
            "cpu_vcpu_hours": round(cpu_hours, 6),
            "memory_gb_hours": round(memory_hours, 6),
            "average_vcpu": round(cpu_hours / window_hours, 6),
            "average_memory_gb": round(memory_hours / window_hours, 6),
            "saturation_known": False,
        }
        return HealthSignal(
            component=component,
            facet=HealthFacet.UTILIZATION,
            status=HealthStatus.UNKNOWN,
            producer_kind=HealthProducerKind.AWS_OBSERVABILITY,
            source="cloudwatch-agentcore-runtime-usage",
            observed_at=observed_at,
            expires_at=observed_at + timedelta(seconds=self._ttl_seconds),
            reason_code="RUNTIME_USAGE_RATE_ONLY",
            attributes=attributes,
        )

    def service_capacity(
        self,
        component: ComponentRef,
        *,
        session_quota: float,
        warning_ratio: float = 0.8,
    ) -> HealthSignal:
        """Read the account/Region Runtime session gauge against an exact quota."""

        now = self._clock()
        results = self._metric_data(
            metric_names={"sessions": "ActiveSessionCount"},
            dimensions=[{"Name": "Service", "Value": _AGENTCORE_RUNTIME_SERVICE}],
            statistic="Maximum",
            start_time=now - timedelta(seconds=self._lookback_seconds),
            end_time=now,
        )
        points = results["sessions"]
        if not points:
            return HealthSignal(
                component=component,
                facet=HealthFacet.SATURATION,
                status=HealthStatus.UNKNOWN,
                producer_kind=HealthProducerKind.AWS_OBSERVABILITY,
                source="cloudwatch-agentcore-active-sessions",
                observed_at=now,
                expires_at=now + timedelta(seconds=self._ttl_seconds),
                reason_code="ACTIVE_SESSION_DATA_MISSING",
                attributes={
                    "metric_scope": "account_region_service",
                    "service": _AGENTCORE_RUNTIME_SERVICE,
                },
            )
        observed_at, active_sessions = max(points, key=lambda item: item[0])
        signal = agentcore_service_capacity_signal(
            component,
            active_sessions=active_sessions,
            session_quota=session_quota,
            warning_ratio=warning_ratio,
            ttl_seconds=self._ttl_seconds,
            observed_at=observed_at,
        )
        return signal.model_copy(
            update={
                "attributes": {
                    **signal.attributes,
                    "data_delay_seconds": max(0, int((now - observed_at).total_seconds())),
                }
            }
        )

    def _metric_data(
        self,
        *,
        metric_names: dict[str, str],
        dimensions: list[dict[str, str]],
        statistic: str,
        start_time: datetime,
        end_time: datetime,
    ) -> dict[str, list[tuple[datetime, float]]]:
        queries = [
            {
                "Id": identifier,
                "MetricStat": {
                    "Metric": {
                        "Namespace": _AGENTCORE_METRIC_NAMESPACE,
                        "MetricName": metric_name,
                        "Dimensions": dimensions,
                    },
                    "Period": self._period_seconds,
                    "Stat": statistic,
                },
                "ReturnData": True,
            }
            for identifier, metric_name in metric_names.items()
        ]
        request = {
            "MetricDataQueries": queries,
            "StartTime": start_time,
            "EndTime": end_time,
            "ScanBy": "TimestampAscending",
        }
        pages: Iterable[dict[str, Any]]
        if (
            hasattr(self._client, "can_paginate")
            and self._client.can_paginate("get_metric_data")
            and hasattr(self._client, "get_paginator")
        ):
            pages = self._client.get_paginator("get_metric_data").paginate(**request)
        else:
            pages = (self._client.get_metric_data(**request),)
        values: dict[str, list[tuple[datetime, float]]] = {
            identifier: [] for identifier in metric_names
        }
        for page in pages:
            for result in page.get("MetricDataResults", []):
                identifier = str(result.get("Id") or "")
                if identifier not in values:
                    continue
                for timestamp, raw_value in zip(
                    result.get("Timestamps", []),
                    result.get("Values", []),
                    strict=False,
                ):
                    if not isinstance(timestamp, datetime):
                        continue
                    value = float(raw_value)
                    if value < 0 or not math.isfinite(value):
                        continue
                    if timestamp.tzinfo is None:
                        timestamp = timestamp.replace(tzinfo=UTC)
                    values[identifier].append((timestamp, value))
        return values


def _aws_error_code(exc: Exception) -> str:
    response = getattr(exc, "response", {})
    if isinstance(response, dict):
        return str(response.get("Error", {}).get("Code") or "")
    return ""


def _is_endpoint_error(exc: Exception) -> bool:
    return type(exc).__name__ in {
        "BotoCoreError",
        "ConnectTimeoutError",
        "ConnectionClosedError",
        "EndpointConnectionError",
        "ReadTimeoutError",
    }


def _chunks(values: list[str], size: int) -> Iterable[tuple[str, ...]]:
    for start in range(0, len(values), size):
        yield tuple(values[start : start + size])


def _aws_health_event_status(
    *,
    category: str,
    scope_code: str,
    affected_entities: int,
) -> HealthStatus:
    if category == "issue":
        if scope_code == "PUBLIC":
            return HealthStatus.DEGRADED
        return HealthStatus.UNHEALTHY if affected_entities else HealthStatus.UNKNOWN
    if category in {"accountNotification", "investigation", "scheduledChange"}:
        return HealthStatus.DEGRADED
    return HealthStatus.UNKNOWN


def _worst_health_status(statuses: list[HealthStatus]) -> HealthStatus:
    severity = {
        HealthStatus.HEALTHY: 0,
        HealthStatus.BUSY: 1,
        HealthStatus.DEGRADED: 2,
        HealthStatus.DRAINING: 3,
        HealthStatus.UNKNOWN: 4,
        HealthStatus.UNHEALTHY: 5,
    }
    return max(statuses, key=severity.__getitem__)
