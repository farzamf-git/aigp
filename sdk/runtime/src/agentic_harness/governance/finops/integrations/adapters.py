"""Dependency-free identity, Gateway, inference, cache, and trace adapters."""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping
from typing import Any

from agentic_harness.governance.finops.contracts.models import AllocationContext

CANONICAL_COST_DIMENSIONS = (
    "application",
    "environment",
    "use_case",
    "cost_center",
    "business_unit",
    "component",
)


def _read(value: Any, *path: str) -> Any:
    current = value
    for part in path:
        if current is None:
            return None
        current = (
            current.get(part) if isinstance(current, Mapping) else getattr(current, part, None)
        )
    return current


def digest_reference(secret: bytes, kind: str, value: Any) -> str | None:
    if value is None or value == "":
        return None
    if len(secret) < 32:
        raise ValueError("FinOps reference HMAC secret must contain at least 32 bytes")
    digest = hmac.new(
        secret,
        f"{kind}\0{value}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return f"hmac-sha256:{digest}"


def allocation_from_identity(
    identity: Any,
    *,
    secret: bytes,
    application: str,
    environment: str,
    use_case: str,
    agent_ref: str | None = None,
    target_ref: str | None = None,
    model_ref: str | None = None,
    contract_ref: str | None = None,
    prompt_ref: str | None = None,
    policy_ref: str | None = None,
    trace_ref: str | None = None,
    cost_center: str | None = None,
    business_unit: str | None = None,
) -> AllocationContext:
    """Build safe financial ownership from an IdentityContext or look-alike."""

    return AllocationContext(
        application=application,
        environment=environment,
        use_case=use_case,
        cost_center=cost_center,
        business_unit=business_unit,
        tenant_ref=digest_reference(
            secret,
            "tenant",
            _read(identity, "principal", "tenant_id"),
        ),
        agent_ref=agent_ref or _read(identity, "agent", "agent_id"),
        workload_ref=_read(identity, "workload", "workload_id"),
        user_ref=digest_reference(
            secret,
            "user",
            _read(identity, "principal", "subject_key"),
        ),
        principal_ref=digest_reference(
            secret, "principal", _read(identity, "principal", "subject_key")
        ),
        workflow_ref=digest_reference(secret, "workflow", _read(identity, "job", "job_id")),
        target_ref=target_ref,
        model_ref=model_ref,
        contract_ref=contract_ref,
        prompt_ref=prompt_ref,
        policy_ref=policy_ref,
        trace_ref=trace_ref,
    )


def allocation_from_identity_evidence(
    evidence: Any,
    *,
    application: str,
    environment: str,
    use_case: str,
    cost_center: str | None = None,
    business_unit: str | None = None,
) -> AllocationContext:
    """Build financial ownership from already-safe identity evidence references."""

    return AllocationContext(
        application=application,
        environment=environment,
        use_case=use_case,
        cost_center=cost_center,
        business_unit=business_unit,
        tenant_ref=_read(evidence, "tenant_ref"),
        agent_ref=_read(evidence, "agent_ref"),
        workload_ref=_read(evidence, "workload_ref"),
        user_ref=_read(evidence, "principal_ref"),
        principal_ref=_read(evidence, "principal_ref"),
        workflow_ref=_read(evidence, "job_ref"),
        target_ref=_read(evidence, "target_ref"),
        contract_ref=_read(evidence, "contract_ref"),
        policy_ref=_read(evidence, "policy_ref"),
    )


def bedrock_request_metadata(
    allocation: AllocationContext,
    *,
    phase: str | None = None,
    allowed_keys: tuple[str, ...] = (
        "application",
        "environment",
        "use_case",
        "agent",
        "phase",
    ),
) -> dict[str, str]:
    """Return the privacy allowlisted five-field Bedrock metadata envelope."""

    values = {
        "application": allocation.application,
        "environment": allocation.environment,
        "use_case": allocation.use_case,
        "agent": allocation.agent_ref,
        "phase": phase,
    }
    invalid = set(allowed_keys) - values.keys()
    if invalid:
        raise ValueError("unsupported Bedrock request metadata keys: " + ", ".join(sorted(invalid)))
    return {key: str(values[key])[:256] for key in allowed_keys if values.get(key) is not None}


def cost_allocation_tags(
    allocation: AllocationContext,
    *,
    component: str,
    agentcore: Any | None = None,
) -> dict[str, str]:
    """Return the canonical low-cardinality AWS resource tag envelope.

    Opaque principal, tenant, workflow, trace, and invocation references are
    intentionally excluded because cost-allocation tags are durable billing
    dimensions and should not carry high-cardinality or personal identifiers.
    """

    values = {
        "application": allocation.application,
        "environment": allocation.environment,
        "use_case": allocation.use_case,
        "cost_center": allocation.cost_center,
        "business_unit": allocation.business_unit,
        "component": component,
    }
    tags = {
        key.replace("_", "-"): str(value)[:256]
        for key, value in values.items()
        if value is not None
    }
    if agentcore is not None:
        dimensions = getattr(agentcore, "cost_allocation_dimensions", None)
        if callable(dimensions):
            tags.update(dimensions())
    return tags


class AgenticObservabilityHook:
    """Translate FinOps events into bounded reusable observability calls."""

    def __init__(self, instrumentation: Any) -> None:
        self._instrumentation = instrumentation

    def __call__(self, name: str, attributes: dict[str, Any]) -> None:
        self._instrumentation.event(name, attributes=attributes)
        self._instrumentation.counter(
            "agentic.finops.events",
            attributes={
                key: attributes[key]
                for key in ("kind", "service", "operation", "outcome", "action")
                if key in attributes
            },
        )
        cost_microunits = attributes.get("cost_microunits")
        if isinstance(cost_microunits, int) and cost_microunits >= 0:
            self._instrumentation.counter(
                "agentic.finops.estimated_cost_microunits",
                cost_microunits,
                attributes={
                    key: attributes[key]
                    for key in ("kind", "service", "operation", "currency")
                    if key in attributes
                },
            )
