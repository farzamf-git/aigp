"""AWS Lambda entry point for the optional AgentCore Gateway identity interceptor.

AgentCore Gateway invokes a single Lambda for each configured interception
point. This module mounts the reusable request/response interceptor builders
over one :class:`~agentic_harness.shared.identity.service.IdentityService` and dispatches to the
correct leg per invocation, so one deployment artifact serves both the REQUEST
and RESPONSE interception points.

Leg selection, in order:
  1. an explicit ``interceptionPoint``/``interceptorPoint`` field on the event;
  2. otherwise, the presence of a ``gatewayResponse`` payload => RESPONSE, and a
     ``gatewayRequest`` payload => REQUEST.

The service is built once per container from deployment-owned environment:
  * ``IDENTITY_ENFORCEMENT_MODE`` — ``enforce`` (default) or ``log_only``.
  * ``IDENTITY_GATEWAY_ARN`` and ``IDENTITY_GATEWAY_AGENT_ID`` — the expected
    AgentCore Gateway actor, verified against Lambda client context when present.
  * ``AUDIT_OUTBOX_TABLE_NAME`` — required durable authorization audit sink.
  * ``IDENTITY_SEED_AUTHORITIES`` — optional JSON array of RunAuthority records.
    When present the service authorizes against a store-backed
    :class:`RunAuthorityAuthorizer` (so a revoked/stale authority version denies,
    as required by the stateful identity integration). Missing durable authority
    or audit configuration fails closed.

The handler never raises: every fault fails closed to the deny transform via the
interceptor builders, and interceptor faults publish the ``InterceptorFailure``
metric through the service's sink.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from functools import lru_cache
from typing import Any

from agentic_harness.shared.identity.actors.models import (
    AgentIdentity,
    WorkloadIdentity,
    WorkloadKind,
)
from agentic_harness.shared.identity.authorization.service import IdentityService
from agentic_harness.shared.identity.config import EnforcementMode
from agentic_harness.shared.identity.context import IdentityContext
from agentic_harness.shared.identity.integrations.gateway.interceptor import (
    build_request_interceptor,
    build_response_interceptor,
    deny,
)


def _enforcement_mode() -> EnforcementMode:
    raw = os.environ.get("IDENTITY_ENFORCEMENT_MODE", "enforce").strip().lower()
    return EnforcementMode.LOG_ONLY if raw == "log_only" else EnforcementMode.ENFORCE


def _build_authorizer():
    """Return a store-backed authorizer or fail closed.

    Resolution order:
      1. ``RUN_AUTHORITY_TABLE_NAME`` — the production path: authorize against the
         durable DynamoDB RunAuthority store, so a revoked/version-stale authority
         denies at the interceptor leg.
      2. ``IDENTITY_SEED_AUTHORITIES`` — a JSON array of authorities loaded into an
         in-memory store (local/toy validation without a table).
      3. neither — configuration error.
    """
    from agentic_harness.shared.identity.authorization.service import RunAuthorityAuthorizer

    table_name = os.environ.get("RUN_AUTHORITY_TABLE_NAME")
    if table_name:
        from agentic_harness.shared.identity.integrations.aws.dynamodb import (
            DynamoDBRunAuthorityStore,
        )

        return RunAuthorityAuthorizer(
            DynamoDBRunAuthorityStore(table_name),
            enforcement_mode=_enforcement_mode(),
        )

    seed = os.environ.get("IDENTITY_SEED_AUTHORITIES")
    if not seed:
        raise RuntimeError("RUN_AUTHORITY_TABLE_NAME is required")
    from agentic_harness.shared.identity.delegation.models import RunAuthority
    from agentic_harness.shared.identity.integrations.aws.dynamodb import InMemoryRunAuthorityStore

    store = InMemoryRunAuthorityStore()
    for record in json.loads(seed):
        store.put(RunAuthority.model_validate(record))
    return RunAuthorityAuthorizer(
        store,
        enforcement_mode=_enforcement_mode(),
    )


class _CloudWatchMetricSink:
    def __init__(self, namespace: str, environment: str, *, client=None) -> None:
        if not namespace or not environment:
            raise RuntimeError("metric namespace and environment are required")
        if client is None:
            from agentic_harness.shared.identity.integrations.aws.clients import AwsClientOptions

            client = AwsClientOptions().client("cloudwatch")
        self._client = client
        self._namespace = namespace
        self._environment = environment

    def emit(self, name, value=1, *, dimensions=None) -> None:
        environment_dimension = [{"Name": "environment", "Value": self._environment}]
        detailed_dimensions = [
            {"Name": str(key), "Value": str(item)}
            for key, item in sorted((dimensions or {}).items())
        ]
        metric_data = [
            {
                "MetricName": str(name),
                "Value": value,
                "Unit": "Count",
                "Dimensions": environment_dimension + detailed_dimensions,
            }
        ]
        if detailed_dimensions:
            # Keep an environment-only roll-up so stack alarms do not need to
            # enumerate every bounded diagnostic dimension such as interceptor leg.
            metric_data.append(
                {
                    "MetricName": str(name),
                    "Value": value,
                    "Unit": "Count",
                    "Dimensions": environment_dimension,
                }
            )
        self._client.put_metric_data(
            Namespace=self._namespace,
            MetricData=metric_data,
        )


def _required_environment(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is required")
    return value


def _gateway_identity(event: Mapping[str, Any], lambda_context: Any) -> IdentityContext:
    del event
    gateway_arn = _required_environment("IDENTITY_GATEWAY_ARN")
    agent_id = _required_environment("IDENTITY_GATEWAY_AGENT_ID")
    environment = _required_environment("IDENTITY_ENVIRONMENT")
    arn_parts = gateway_arn.split(":", 5)
    if len(arn_parts) != 6 or arn_parts[2] != "bedrock-agentcore":
        raise RuntimeError("IDENTITY_GATEWAY_ARN is not an AgentCore ARN")
    region, account_id = arn_parts[3], arn_parts[4]
    custom = getattr(getattr(lambda_context, "client_context", None), "custom", None) or {}
    observed_arn = str(custom.get("GATEWAY_ARN") or "")
    observed_account = str(custom.get("GATEWAY_ACCOUNT_ID") or "")
    if observed_arn and observed_arn != gateway_arn:
        raise RuntimeError("AgentCore Gateway ARN does not match deployment identity")
    if observed_account and observed_account != account_id:
        raise RuntimeError("AgentCore Gateway account does not match deployment identity")
    role_arn = os.environ.get("IDENTITY_GATEWAY_ROLE_ARN", "").strip() or None
    request_id = str(
        custom.get("REQUEST_ID") or getattr(lambda_context, "aws_request_id", "") or ""
    )
    return IdentityContext(
        agent=AgentIdentity(
            agent_id=agent_id,
            agent_version=os.environ.get("IDENTITY_GATEWAY_AGENT_VERSION") or None,
            runtime_arn=gateway_arn,
        ),
        workload=WorkloadIdentity(
            workload_id=role_arn or gateway_arn,
            kind=WorkloadKind.AGENTCORE,
            role_arn=role_arn,
            agentcore_workload_arn=gateway_arn,
            account_id=account_id,
            region=region,
            environment=environment,
        ),
        request_id=request_id or None,
    )


def _build_audit_sink():
    from agentic_harness.shared.identity.integrations.aws.dynamodb import DynamoDBAuditOutboxSink

    return DynamoDBAuditOutboxSink(_required_environment("AUDIT_OUTBOX_TABLE_NAME"))


def _build_metric_sink():
    return _CloudWatchMetricSink(
        os.environ.get("IDENTITY_METRIC_NAMESPACE", "AgenticIdentity"),
        _required_environment("IDENTITY_ENVIRONMENT"),
    )


@lru_cache(maxsize=1)
def _service() -> IdentityService:
    return IdentityService(
        mode=_enforcement_mode(),
        authorizer=_build_authorizer(),
        audit_sink=_build_audit_sink(),
        metric_sink=_build_metric_sink(),
        audit_required=True,
    )


def _is_response_event(event: Mapping[str, Any]) -> bool:
    point = str(event.get("interceptionPoint") or event.get("interceptorPoint") or "").upper()
    if point in {"REQUEST", "RESPONSE"}:
        return point == "RESPONSE"
    for wrapper in ("mcp", "http"):
        section = event.get(wrapper)
        if isinstance(section, Mapping) and "gatewayResponse" in section:
            return True
    return False


def handler(event: Mapping[str, Any], context: Any = None) -> dict:
    """AgentCore Gateway interceptor Lambda handler (request + response legs)."""
    try:
        service = _service()

        def base_identity(current_event):
            return _gateway_identity(current_event, context)

        if _is_response_event(event):
            return build_response_interceptor(service, base_identity=base_identity)(event, context)
        return build_request_interceptor(service, base_identity=base_identity)(event, context)
    except Exception:
        try:
            _build_metric_sink().emit("InterceptorFailure", dimensions={"leg": "bootstrap"})
        except Exception:
            pass
        return deny(event, reason="interceptor_bootstrap_failed")


# AgentCore's default handler name is ``lambda_function.lambda_handler``.
lambda_handler = handler
