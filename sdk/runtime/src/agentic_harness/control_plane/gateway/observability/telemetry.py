"""Safe, exporter-neutral gateway telemetry built on agentic-observability."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from time import monotonic
from typing import Any
from urllib.parse import urlparse

from agentic_harness.control_plane.gateway.errors import GatewayProtocolError, GatewayThrottledError
from agentic_harness.control_plane.gateway.targets.common import GatewayTargetDefinition
from agentic_harness.control_plane.gateway.targets.types import TargetProtocol
from agentic_harness.shared.observability import (
    CanonicalEvidence,
    CorrelationContext,
    EventDefinition,
    EventSeverity,
    IdentityEvidence,
    Instrumentation,
    JourneyContext,
    MetricDefinition,
    MetricKind,
    OperationDefinition,
    OperationKind,
    SpanRole,
    correlation_scope,
    current_correlation,
    current_identity_evidence,
    current_journey,
    identity_evidence_scope,
    instrumentation,
    journey_scope,
)

_REQUESTS = MetricDefinition(
    name="agentic.gateway.requests",
    kind=MetricKind.COUNTER,
    unit="{request}",
    allowed_dimensions=frozenset({"protocol", "operation", "status"}),
)
_DURATION = MetricDefinition(
    name="agentic.gateway.duration",
    kind=MetricKind.HISTOGRAM,
    unit="ms",
    allowed_dimensions=frozenset({"protocol", "operation", "status"}),
)
_THROTTLED = MetricDefinition(
    name="agentic.gateway.throttled",
    kind=MetricKind.COUNTER,
    unit="{request}",
    allowed_dimensions=frozenset({"protocol", "operation", "status"}),
)
_RETRY_AFTER = MetricDefinition(
    name="agentic.gateway.retry_after",
    kind=MetricKind.HISTOGRAM,
    unit="s",
    allowed_dimensions=frozenset({"protocol", "operation", "status"}),
)

_KINDS = {
    TargetProtocol.MCP: OperationKind.TOOL,
    TargetProtocol.AGENTCORE_RUNTIME: OperationKind.AGENT,
    TargetProtocol.API: OperationKind.HTTP,
    TargetProtocol.INFERENCE: OperationKind.MODEL,
}

GatewayEvidenceSink = Callable[[CanonicalEvidence], None]
_SAFE_IDENTITY_OVERRIDES = frozenset(
    {
        "actor_binding_ref",
        "decision_ref",
        "policy_ref",
        "policy_mode",
        "release_ref",
    }
)


def gateway_instrumentation() -> Instrumentation:
    """Return no-op-safe default instrumentation for standalone use."""

    return instrumentation("agentic_harness.control_plane.gateway", "0.1.0")


def gateway_identity_evidence(
    identity: Any,
    *,
    definition: GatewayTargetDefinition,
    overrides: dict[str, Any] | None = None,
) -> IdentityEvidence:
    """Enrich only host-projected safe evidence at the Gateway boundary.

    The Gateway may inspect the trusted Identity context for authorization, but
    telemetry never copies its raw identifiers. Applications that need joins
    bind purpose-separated ``IdentityEvidence`` before invoking the Gateway.
    """

    evidence = current_identity_evidence()
    if evidence is None:
        principal = getattr(identity, "principal", None)
        principal_type = getattr(getattr(principal, "principal_type", None), "value", None)
        provider = getattr(getattr(principal, "identity_provider", None), "value", None)
        evidence = IdentityEvidence(
            principal_type=principal_type,
            auth_profile=provider,
            auth_strength=getattr(principal, "auth_strength", None),
        )
    safe_overrides = {
        key: value
        for key, value in dict(overrides or {}).items()
        if key in _SAFE_IDENTITY_OVERRIDES and value is not None
    }
    return evidence.with_overrides(
        target_ref=definition.ref,
        target_type=definition.protocol.value,
        contract_ref=definition.contract.ref,
        **safe_overrides,
    )


@contextmanager
def correlation_for(journey_id: str | None) -> Iterator[None]:
    """Preserve existing bounded correlation while supplying a missing journey."""

    if not journey_id:
        yield
        return
    current = current_correlation()
    correlation = CorrelationContext(
        correlation_id=current.correlation_id if current else None,
        run_id=journey_id,
        session_id=current.session_id if current else None,
        tenant_id=current.tenant_id if current else None,
    )
    with correlation_scope(correlation):
        yield


@contextmanager
def journey_for(journey_id: str | None) -> Iterator[JourneyContext | None]:
    """Bind an explicit journey without replacing a matching host scope."""

    current = current_journey()
    if journey_id is None:
        yield current
        return
    if current is not None and current.journey_id == journey_id:
        yield current
        return
    if current is not None:
        raise GatewayProtocolError("explicit journey_id does not match the active JourneyContext")
    journey = JourneyContext(journey_id=journey_id)
    with journey_scope(journey):
        yield journey


def emit_gateway_evidence(
    sink: GatewayEvidenceSink | None,
    event: str,
    *,
    definition: GatewayTargetDefinition,
    identity: Any = None,
    journey: JourneyContext | None = None,
    outcome: str | None = None,
    decision_effect: str | None = None,
    identity_overrides: dict[str, Any] | None = None,
    attributes: dict[str, Any] | None = None,
) -> None:
    """Emit safe target evidence through an optional host-owned sink."""

    if sink is None or journey is None:
        return
    try:
        evidence = gateway_identity_evidence(
            identity,
            definition=definition,
            overrides=identity_overrides,
        )
        sink(
            CanonicalEvidence(
                event=event,
                journey=journey,
                identity=evidence,
                enforcement_point="agentcore-gateway",
                decision_effect=decision_effect,
                outcome=outcome,
                action=definition.identity.action,
                resource_ref=definition.ref,
                attributes={
                    "gateway.protocol": definition.protocol.value,
                    "gateway.contract.ref": definition.contract.ref,
                    **dict(attributes or {}),
                },
            )
        )
    except Exception:
        return


@contextmanager
def gateway_operation(
    *,
    instrumentation_instance: Instrumentation | None,
    operation: str,
    definition: GatewayTargetDefinition,
    endpoint: str,
    identity: Any = None,
    attributes: dict[str, Any] | None = None,
) -> Iterator[None]:
    """Trace and meter one invocation without recording payloads or credentials."""

    obs = instrumentation_instance or gateway_instrumentation()
    host = urlparse(endpoint).hostname
    operation_definition = OperationDefinition(
        name=f"gateway.{operation}",
        kind=_KINDS[definition.protocol],
        span_role=SpanRole.CLIENT,
        provider_name="aws.bedrock-agentcore",
        model=definition.model_id
        if definition.protocol == TargetProtocol.INFERENCE and hasattr(definition, "model_id")
        else None,
        tool_name=definition.name if definition.protocol == TargetProtocol.MCP else None,
        agent_name=(
            definition.name if definition.protocol == TargetProtocol.AGENTCORE_RUNTIME else None
        ),
        server_address=host,
        attributes={
            "gateway.target.ref": definition.ref,
            "gateway.contract.ref": definition.contract.ref,
            "gateway.protocol": definition.protocol.value,
            **(
                {"gateway.action_group": definition.name}
                if definition.protocol == TargetProtocol.INFERENCE
                else {}
            ),
        },
    )
    started = monotonic()
    status = "ok"
    evidence = gateway_identity_evidence(identity, definition=definition)
    with (
        identity_evidence_scope(evidence),
        obs.operation(
            operation_definition,
            attributes=attributes,
        ),
    ):
        try:
            yield
        except BaseException as exc:
            status = "throttled" if isinstance(exc, GatewayThrottledError) else "error"
            obs.event(
                EventDefinition(
                    name=(
                        "gateway.operation.throttled"
                        if status == "throttled"
                        else "gateway.operation.error"
                    ),
                    severity=(
                        EventSeverity.WARNING if status == "throttled" else EventSeverity.ERROR
                    ),
                ),
                attributes={
                    "operation": operation,
                    "protocol": definition.protocol.value,
                    "error.type": type(exc).__name__,
                },
            )
            if isinstance(exc, GatewayThrottledError):
                throttle_dimensions = {
                    "protocol": definition.protocol.value,
                    "operation": operation,
                    "status": status,
                }
                obs.counter(_THROTTLED, attributes=throttle_dimensions)
                if exc.retry_after_seconds is not None:
                    obs.histogram(
                        _RETRY_AFTER,
                        exc.retry_after_seconds,
                        attributes=throttle_dimensions,
                    )
            raise
        finally:
            dimensions = {
                "protocol": definition.protocol.value,
                "operation": operation,
                "status": status,
            }
            obs.counter(_REQUESTS, attributes=dimensions)
            obs.histogram(
                _DURATION,
                (monotonic() - started) * 1000,
                attributes=dimensions,
            )
