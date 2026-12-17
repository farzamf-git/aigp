"""Provider-neutral extraction and construction of immutable usage facts."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from agentic_harness.governance.finops.contracts.models import (
    AgentCoreAttribution,
    AgentCoreComputeType,
    AgentCorePlatformVersion,
    AllocationContext,
    CostEstimate,
    PricingStatus,
    UsageEvent,
    UsageKind,
)


def _finite_non_negative(value: Any, *, name: str) -> Decimal:
    try:
        quantity = Decimal(str(value))
    except (TypeError, ValueError) as error:
        raise ValueError(f"{name} must be a finite non-negative number") from error
    if quantity < 0 or not quantity.is_finite():
        raise ValueError(f"{name} must be a finite non-negative number")
    return quantity


def converse_quantities(
    result: Mapping[str, Any],
    *,
    cache_tokens_included_in_input: bool = False,
) -> dict[str, Decimal]:
    """Extract normalized token quantities without trusting invalid values.

    Bedrock Mantle/OpenAI Responses reports cached tokens as a subset of
    ``input_tokens``. Set ``cache_tokens_included_in_input`` for that API so
    cached tokens are not charged once at standard input rates and again at
    cache read/write rates.
    """

    usage = result.get("usage") or {}
    fields = {
        "input_tokens": "inputTokens",
        "output_tokens": "outputTokens",
        "cache_read_input_tokens": "cacheReadInputTokens",
        "cache_write_input_tokens": "cacheWriteInputTokens",
    }
    quantities: dict[str, Decimal] = {}
    for unit, source in fields.items():
        try:
            quantities[unit] = Decimal(str(int(usage.get(source, 0) or 0)))
        except (TypeError, ValueError):
            quantities[unit] = Decimal("0")
    if cache_tokens_included_in_input:
        cached = quantities["cache_read_input_tokens"] + quantities["cache_write_input_tokens"]
        quantities["input_tokens"] = max(
            Decimal("0"),
            quantities["input_tokens"] - cached,
        )
    return quantities


def agentcore_runtime_reservation_quantities(
    *,
    vcpu_seconds: Decimal | int | str,
    memory_gb_seconds: Decimal | int | str,
) -> dict[str, Decimal]:
    """Normalize explicit conservative Runtime reservation inputs.

    These are caller-selected upper bounds for admission control, not a
    configured microVM shape and not a substitute for post-invocation vended
    usage.
    """

    return {
        "runtime_vcpu_hours": _finite_non_negative(
            vcpu_seconds,
            name="vCPU-seconds",
        )
        / Decimal("3600"),
        "runtime_memory_gb_hours": _finite_non_negative(
            memory_gb_seconds,
            name="memory GB-seconds",
        )
        / Decimal("3600"),
    }


def agentcore_runtime_quantities(record: Mapping[str, Any]) -> dict[str, Decimal]:
    """Extract actual Runtime consumption and normalize seconds to billing hours.

    The current vended log exposes hour-normalized quantities. Legacy adapters
    may instead supply the underlying actual vCPU-seconds and peak-memory
    GB-seconds.
    """

    fields = {
        "runtime_vcpu_hours": (
            "agent.runtime.vcpu.hours.used",
            "agent.runtime.vcpu.seconds.used",
            "vcpu.hours",
        ),
        "runtime_memory_gb_hours": (
            "agent.runtime.memory.gb_hours.used",
            "agent.runtime.memory.gb_seconds.used",
            "memory.gb_hours",
        ),
    }
    quantities: dict[str, Decimal] = {}
    for unit, (official_hours, seconds_source, legacy_hours) in fields.items():
        source = next(
            (
                candidate
                for candidate in (official_hours, seconds_source, legacy_hours)
                if candidate in record
            ),
            official_hours,
        )
        try:
            quantity = _finite_non_negative(record.get(source, 0) or 0, name=source)
        except ValueError:
            quantity = Decimal("0")
        if source == seconds_source:
            quantity /= Decimal("3600")
        quantities[unit] = quantity
    return quantities


def agentcore_runtime_metric_dimensions(
    attribution: AgentCoreAttribution,
) -> dict[str, str]:
    """Return the documented AgentCore Runtime CloudWatch dimension set."""

    if not attribution.runtime_arn or not attribution.runtime_endpoint:
        raise ValueError("AgentCore Runtime metric lookup requires runtime ARN and endpoint")
    runtime_name = attribution.runtime_arn.rsplit("/", 1)[-1]
    return {
        "Service": "AgentCore.Runtime",
        "Resource": attribution.runtime_arn,
        "Name": f"{runtime_name}::{attribution.runtime_endpoint}",
    }


def _validate_agentcore_usage_record(
    record: Mapping[str, Any],
    attribution: AgentCoreAttribution,
) -> None:
    """Reject vended usage records that do not match their deployment binding."""

    bindings = (
        ("resource_arn", attribution.runtime_arn),
        ("account.id", attribution.aws_account_id),
        ("region", attribution.aws_region),
    )
    for field, expected in bindings:
        actual = record.get(field)
        if expected is not None and actual not in (None, "", expected):
            raise ValueError(f"AgentCore usage record {field} does not match attribution binding")


def usage_event(
    *,
    estimator,
    allocation: AllocationContext,
    kind: UsageKind,
    service: str,
    operation: str,
    quantities: dict[str, Decimal | int | str],
    resource_ref: str | None = None,
    invocation_ref: str | None = None,
    provider_request_ref: str | None = None,
    agentcore: AgentCoreAttribution | None = None,
    pricing_dimensions: dict[str, str] | None = None,
    require_exact_dimensions: bool = False,
    outcome: str = "success",
    fallback_estimate: CostEstimate | None = None,
    attributes: dict[str, str | int | bool] | None = None,
) -> UsageEvent:
    """Create one content-free usage event with conservative unknown pricing."""

    estimate = estimator.estimate(
        service=service,
        operation=operation,
        quantities=quantities,
        resource_ref=resource_ref,
        pricing_dimensions=pricing_dimensions,
        require_exact_dimensions=require_exact_dimensions,
    )
    if estimate.pricing_status is not PricingStatus.PRICED and fallback_estimate is not None:
        estimate = estimate.model_copy(
            update={
                "amount": max(estimate.amount, fallback_estimate.amount),
                "pricing_status": estimate.pricing_status,
                "unpriced_units": estimate.unpriced_units,
            }
        )
    return UsageEvent(
        kind=kind,
        service=service,
        operation=operation,
        resource_ref=resource_ref,
        invocation_ref=invocation_ref,
        provider_request_ref=provider_request_ref,
        agentcore=agentcore,
        quantities={key: Decimal(str(value)) for key, value in quantities.items()},
        estimate=estimate,
        allocation=allocation,
        outcome=outcome,
        attributes=attributes or {},
    )


def agentcore_runtime_usage_event(
    *,
    estimator,
    allocation: AllocationContext,
    record: Mapping[str, Any],
    attribution: AgentCoreAttribution,
    invocation_ref: str | None = None,
    provider_request_ref: str | None = None,
    outcome: str = "success",
    fallback_estimate: CostEstimate | None = None,
) -> UsageEvent:
    """Create a Runtime usage fact from GA vended usage logs.

    Runtime V2 microVM usage is priced from actual vCPU-seconds and peak-memory
    GB-seconds normalized to billing hours. It always requires an exact
    platform/compute-dimensional rate-card match, preventing a generic V1 line
    from silently pricing V2 usage.
    """

    _validate_agentcore_usage_record(record, attribution)
    if (
        attribution.platform_version is AgentCorePlatformVersion.V2
        and attribution.compute_type is AgentCoreComputeType.MICROVM
    ):
        required_sources = (
            (
                "agent.runtime.vcpu.hours.used",
                "agent.runtime.vcpu.seconds.used",
                "vcpu.hours",
            ),
            (
                "agent.runtime.memory.gb_hours.used",
                "agent.runtime.memory.gb_seconds.used",
                "memory.gb_hours",
            ),
        )
        if any(
            not any(source in record for source in alternatives)
            for alternatives in required_sources
        ):
            raise ValueError(
                "AgentCore Runtime V2 microVM usage requires explicit observed "
                "vCPU and peak-memory consumption"
            )
    dimensions = attribution.pricing_dimensions()
    require_exact = attribution.platform_version is AgentCorePlatformVersion.V2
    return usage_event(
        estimator=estimator,
        allocation=allocation,
        kind=UsageKind.RUNTIME,
        service="agentcore-runtime",
        operation="active-compute",
        quantities=agentcore_runtime_quantities(record),
        resource_ref=attribution.runtime_arn,
        invocation_ref=invocation_ref,
        provider_request_ref=provider_request_ref,
        agentcore=attribution,
        pricing_dimensions=dimensions,
        require_exact_dimensions=require_exact,
        outcome=outcome,
        fallback_estimate=fallback_estimate,
        attributes={"telemetry_source": "agentcore-runtime-vended-usage-log"},
    )
