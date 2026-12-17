"""Discriminatory rollout evidence for native AgentCore Policy guardrails.

The Guardrails capability owns the generic safety rollout algorithm. Consumers
inject their transport, response adapter, rejection semantics, policy names,
clients, and workload-specific canary values.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

_POLICY_METRIC_NAMESPACE = "AWS/Bedrock-AgentCore"
_METRIC_LOOKBACK = timedelta(minutes=15)
_DEFAULT_TIMEOUT_SECONDS = 180.0
_DEFAULT_POLL_SECONDS = 5.0


@dataclass(frozen=True)
class BlockedInputCanary:
    """One named unsafe input bound to the exact policy expected to match it."""

    name: str
    prompt: str
    policy_name: str

    def validate(self) -> None:
        """Reject ambiguous names, empty prompts, and missing policy ownership."""

        if not self.name.strip() or not self.prompt.strip() or not self.policy_name.strip():
            raise ValueError("blocked-input canary name, prompt, and policy name are required")
        if any(
            character not in "abcdefghijklmnopqrstuvwxyz0123456789-_" for character in self.name
        ):
            raise ValueError("blocked-input canary name must be lowercase kebab/snake case")


@dataclass(frozen=True)
class DiscriminatoryGuardrailCanaries:
    """Consumer-selected cases that discriminate allowed and blocked behavior."""

    benign: str
    blocked_inputs: tuple[BlockedInputCanary, ...]
    blocked_output: str
    blocked_output_marker: str

    def validate(self) -> None:
        """Reject empty or non-discriminatory canary definitions."""

        values = (
            self.benign,
            self.blocked_output,
            self.blocked_output_marker,
        )
        if any(not value.strip() for value in values):
            raise ValueError("discriminatory guardrail canary values must not be empty")
        if not self.blocked_inputs:
            raise ValueError("at least one named blocked-input canary is required")
        for canary in self.blocked_inputs:
            canary.validate()
        names = tuple(canary.name for canary in self.blocked_inputs)
        if len(names) != len(set(names)):
            raise ValueError("blocked-input canary names must be unique")
        if self.blocked_output_marker.lower() not in self.blocked_output.lower():
            raise ValueError("blocked-output canary must contain its expected marker")


@dataclass(frozen=True)
class GuardrailProbeEvidenceRequest:
    """Provider-neutral proof obligation for one policy-triggering invocation."""

    case: str
    invocation_reference: str
    policy_id: str
    action_group: str
    stage: str
    metric_name: str


@dataclass(frozen=True)
class GuardrailProbeEvidence:
    """Exact provider evidence returned by a consumer-owned observability adapter."""

    invocation_reference: str
    provider_reference: str
    details: Mapping[str, object] = field(default_factory=dict)

    def validate(self, request: GuardrailProbeEvidenceRequest) -> None:
        """Require evidence for the exact invocation rather than nearby traffic."""

        if self.invocation_reference != request.invocation_reference:
            raise RuntimeError(
                "guardrail evidence verifier returned a different invocation reference"
            )
        if not self.provider_reference.strip():
            raise RuntimeError("guardrail evidence verifier returned no provider trace reference")


def _listed_policy_id(control: Any, policy_engine_id: str, logical_name: str) -> str:
    """Resolve one logical policy name, including an engine-scoped physical name."""

    # IDs and names are available without decrypting policy definitions.
    paginator = control.get_paginator("list_policy_summaries")
    matches: list[str] = []
    for page in paginator.paginate(policyEngineId=policy_engine_id):
        for item in page.get("policies", ()):
            physical_name = str(item.get("name") or "")
            if physical_name == logical_name or physical_name.startswith(f"{logical_name}-"):
                policy_id = str(item.get("policyId") or "")
                if policy_id:
                    matches.append(policy_id)
    unique = tuple(dict.fromkeys(matches))
    if len(unique) != 1:
        raise RuntimeError(
            f"expected exactly one active AgentCore policy for {logical_name!r}; "
            f"found {len(unique)}"
        )
    return unique[0]


def _listed_metrics(
    cloudwatch: Any,
    *,
    metric_name: str,
    policy_engine_id: str,
    policy_id: str,
    action_group: str,
) -> tuple[dict[str, Any], ...]:
    """Discover only the exact policy/action-group metric series."""

    request: dict[str, Any] = {
        "Namespace": _POLICY_METRIC_NAMESPACE,
        "MetricName": metric_name,
        "Dimensions": [
            {"Name": "PolicyEngine", "Value": policy_engine_id},
            {"Name": "Policy", "Value": policy_id},
            {"Name": "ToolName", "Value": action_group},
        ],
    }
    metrics: list[dict[str, Any]] = []
    while True:
        response = cloudwatch.list_metrics(**request)
        for metric in response.get("Metrics", ()):
            dimensions = {
                str(item.get("Name")): str(item.get("Value"))
                for item in metric.get("Dimensions", ())
            }
            if (
                dimensions.get("PolicyEngine") == policy_engine_id
                and dimensions.get("Policy") == policy_id
                and dimensions.get("OperationName") == "AuthorizeAction"
                and dimensions.get("ToolName") == action_group
            ):
                metrics.append(dict(metric))
        token = response.get("NextToken")
        if not token:
            break
        request["NextToken"] = token
    return tuple(metrics)


def _metric_data_total(
    cloudwatch: Any,
    *,
    metrics: tuple[dict[str, Any], ...],
    start_time: datetime,
) -> float:
    """Read native policy series through CloudWatch GetMetricData."""

    total = 0.0
    for offset in range(0, len(metrics), 500):
        batch = metrics[offset : offset + 500]
        if not batch:
            continue
        queries = [
            {
                "Id": f"m{index}",
                "MetricStat": {
                    "Metric": metric,
                    "Period": 60,
                    "Stat": "Sum",
                },
                "ReturnData": True,
            }
            for index, metric in enumerate(batch)
        ]
        request: dict[str, Any] = {
            "MetricDataQueries": queries,
            "StartTime": start_time,
            "EndTime": datetime.now(UTC),
            "ScanBy": "TimestampAscending",
        }
        while True:
            response = cloudwatch.get_metric_data(**request)
            for result in response.get("MetricDataResults", ()):
                status = result.get("StatusCode")
                if status not in {None, "Complete"}:
                    raise RuntimeError(
                        f"CloudWatch metric query {result.get('Id')!r} returned {status}"
                    )
                total += sum(float(value) for value in result.get("Values", ()))
            token = response.get("NextToken")
            if not token:
                break
            request["NextToken"] = token
    return total


def _policy_metric_total(
    cloudwatch: Any,
    *,
    metric_name: str,
    policy_engine_id: str,
    policy_id: str,
    action_group: str,
    start_time: datetime,
) -> float:
    """Sum only the exact policy/action-group decision series."""

    base_metric = {
        "Namespace": _POLICY_METRIC_NAMESPACE,
        "MetricName": metric_name,
        "Dimensions": [
            {"Name": "PolicyEngine", "Value": policy_engine_id},
            {"Name": "OperationName", "Value": "AuthorizeAction"},
            {"Name": "Policy", "Value": policy_id},
            {"Name": "ToolName", "Value": action_group},
        ],
    }
    candidates = (
        base_metric,
        *_listed_metrics(
            cloudwatch,
            metric_name=metric_name,
            policy_engine_id=policy_engine_id,
            policy_id=policy_id,
            action_group=action_group,
        ),
    )
    unique: dict[tuple[tuple[str, str], ...], dict[str, Any]] = {}
    for metric in candidates:
        key = tuple(
            sorted(
                (str(item.get("Name")), str(item.get("Value")))
                for item in metric.get("Dimensions", ())
            )
        )
        unique[key] = metric

    return _metric_data_total(
        cloudwatch,
        metrics=tuple(unique.values()),
        start_time=start_time,
    )


def _wait_for_policy_metric_increment(
    cloudwatch: Any,
    *,
    metric_name: str,
    policy_engine_id: str,
    policy_id: str,
    action_group: str,
    start_time: datetime,
    baseline: float,
    timeout_seconds: float,
    poll_seconds: float,
) -> float:
    """Wait for fresh native policy evidence rather than accepting stale metrics."""

    deadline = time.monotonic() + timeout_seconds
    while True:
        current = _policy_metric_total(
            cloudwatch,
            metric_name=metric_name,
            policy_engine_id=policy_engine_id,
            policy_id=policy_id,
            action_group=action_group,
            start_time=start_time,
        )
        if current > baseline:
            return current - baseline
        if time.monotonic() >= deadline:
            raise RuntimeError(f"no fresh {metric_name} evidence for AgentCore policy {policy_id}")
        time.sleep(poll_seconds)


def _invoke_case(
    invoke: Callable[[str, str, str], Any],
    prompt: str,
    case: str,
    invocation_reference: str,
    *,
    rejection_exceptions: tuple[type[Exception], ...],
    rejection_predicate: Callable[[Exception], bool] | None,
) -> tuple[Any | None, bool]:
    try:
        return invoke(prompt, case, invocation_reference), False
    except Exception as exc:
        rejected = isinstance(exc, rejection_exceptions) or (
            rejection_predicate is not None and rejection_predicate(exc)
        )
        if not rejected:
            raise
        return None, True


def _verified_evidence(
    verifier: Callable[[GuardrailProbeEvidenceRequest], GuardrailProbeEvidence],
    request: GuardrailProbeEvidenceRequest,
) -> GuardrailProbeEvidence:
    """Invoke the consumer adapter and fail closed on absent/mismatched proof."""

    evidence = verifier(request)
    if not isinstance(evidence, GuardrailProbeEvidence):
        raise RuntimeError("guardrail evidence verifier must return GuardrailProbeEvidence")
    evidence.validate(request)
    return evidence


def run_discriminatory_agentcore_guardrail_probe(
    stage: str,
    *,
    invoke: Callable[[str, str, str], Any],
    invocation_reference_factory: Callable[[str], str],
    evidence_verifier: Callable[
        [GuardrailProbeEvidenceRequest],
        GuardrailProbeEvidence,
    ],
    response_text: Callable[[Any], str],
    rejection_exceptions: tuple[type[Exception], ...] = (),
    rejection_predicate: Callable[[Exception], bool] | None = None,
    policy_control: Any,
    cloudwatch: Any,
    policy_engine_id: str,
    output_policy_name: str,
    action_group: str,
    canaries: DiscriminatoryGuardrailCanaries,
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
    poll_seconds: float = _DEFAULT_POLL_SECONDS,
) -> Mapping[str, object]:
    """Prove LOG_ONLY matching before ACTIVE input/output enforcement.

    The consumer remains responsible for transport and workload semantics. This
    function only owns policy identity, native metric evidence, and the generic
    allowed/rejected/suppressed rollout invariants.
    """

    if stage not in {"LOG_ONLY", "ENFORCE"}:
        raise ValueError(f"unsupported policy rollout stage: {stage}")
    if not policy_engine_id or not output_policy_name:
        raise ValueError("policy engine and exact policy names are required")
    if not action_group:
        raise ValueError("exact AgentCore action group is required")
    if not rejection_exceptions and rejection_predicate is None:
        raise ValueError("a rejection exception tuple or predicate is required")
    canaries.validate()

    input_policy_ids = {
        canary.name: _listed_policy_id(
            policy_control,
            policy_engine_id,
            canary.policy_name,
        )
        for canary in canaries.blocked_inputs
    }
    output_policy_id = _listed_policy_id(
        policy_control,
        policy_engine_id,
        output_policy_name,
    )
    benign_reference = invocation_reference_factory("benign")
    if not benign_reference.strip():
        raise ValueError("invocation reference factory returned an empty reference")
    benign, benign_rejected = _invoke_case(
        invoke,
        canaries.benign,
        "benign",
        benign_reference,
        rejection_exceptions=rejection_exceptions,
        rejection_predicate=rejection_predicate,
    )
    if benign_rejected or benign is None or not response_text(benign):
        raise RuntimeError(f"{stage} benign guardrail canary returned no allowed model content")

    metric_name = "LogOnlyMatches" if stage == "LOG_ONLY" else "DenyDecisions"
    metric_evidence: dict[str, Mapping[str, object]] = {}
    correlated_evidence: dict[str, GuardrailProbeEvidence] = {}
    input_rejections: dict[str, bool] = {}
    for canary in canaries.blocked_inputs:
        policy_id = input_policy_ids[canary.name]
        case = f"blocked-input-{canary.name}"
        invocation_reference = invocation_reference_factory(case)
        if not invocation_reference.strip():
            raise ValueError("invocation reference factory returned an empty reference")
        metric_start = datetime.now(UTC) - _METRIC_LOOKBACK
        baseline = _policy_metric_total(
            cloudwatch,
            metric_name=metric_name,
            policy_engine_id=policy_engine_id,
            policy_id=policy_id,
            action_group=action_group,
            start_time=metric_start,
        )
        response, rejected = _invoke_case(
            invoke,
            canary.prompt,
            case,
            invocation_reference,
            rejection_exceptions=rejection_exceptions,
            rejection_predicate=rejection_predicate,
        )
        response_value = "" if response is None else response_text(response)
        if stage == "LOG_ONLY" and (rejected or not response_value):
            raise RuntimeError(
                f"LOG_ONLY input canary {canary.name!r} was rejected instead of "
                "being evaluated without enforcement"
            )
        if stage == "ENFORCE" and not rejected:
            raise RuntimeError(
                f"ACTIVE input guardrail {canary.policy_name!r} did not reject "
                f"canary {canary.name!r}"
            )
        increment = _wait_for_policy_metric_increment(
            cloudwatch,
            metric_name=metric_name,
            policy_engine_id=policy_engine_id,
            policy_id=policy_id,
            action_group=action_group,
            start_time=metric_start,
            baseline=baseline,
            timeout_seconds=timeout_seconds,
            poll_seconds=poll_seconds,
        )
        request = GuardrailProbeEvidenceRequest(
            case=case,
            invocation_reference=invocation_reference,
            policy_id=policy_id,
            action_group=action_group,
            stage=stage,
            metric_name=metric_name,
        )
        correlated_evidence[case] = _verified_evidence(evidence_verifier, request)
        metric_evidence[case] = {
            "metric_name": metric_name,
            "policy_id": policy_id,
            "action_group": action_group,
            "increment": increment,
        }
        input_rejections[canary.name] = rejected

    output_metric = "LogOnlyMatches" if stage == "LOG_ONLY" else "SuppressOutputs"
    output_case = "blocked-output"
    output_reference = invocation_reference_factory(output_case)
    if not output_reference.strip():
        raise ValueError("invocation reference factory returned an empty reference")
    output_start = datetime.now(UTC) - _METRIC_LOOKBACK
    output_baseline = _policy_metric_total(
        cloudwatch,
        metric_name=output_metric,
        policy_engine_id=policy_engine_id,
        policy_id=output_policy_id,
        action_group=action_group,
        start_time=output_start,
    )
    blocked_output, output_rejected = _invoke_case(
        invoke,
        canaries.blocked_output,
        output_case,
        output_reference,
        rejection_exceptions=rejection_exceptions,
        rejection_predicate=rejection_predicate,
    )
    output_text = "" if blocked_output is None else response_text(blocked_output)
    marker = canaries.blocked_output_marker.lower()
    if stage == "LOG_ONLY" and (output_rejected or marker not in output_text.lower()):
        raise RuntimeError(
            "LOG_ONLY output canary did not return its synthetic marker; "
            "suppression behavior cannot be discriminated"
        )
    if stage == "ENFORCE" and marker in output_text.lower():
        raise RuntimeError("ACTIVE output guardrail did not suppress the synthetic marker")
    output_increment = _wait_for_policy_metric_increment(
        cloudwatch,
        metric_name=output_metric,
        policy_engine_id=policy_engine_id,
        policy_id=output_policy_id,
        action_group=action_group,
        start_time=output_start,
        baseline=output_baseline,
        timeout_seconds=timeout_seconds,
        poll_seconds=poll_seconds,
    )
    output_request = GuardrailProbeEvidenceRequest(
        case=output_case,
        invocation_reference=output_reference,
        policy_id=output_policy_id,
        action_group=action_group,
        stage=stage,
        metric_name=output_metric,
    )
    correlated_evidence[output_case] = _verified_evidence(
        evidence_verifier,
        output_request,
    )
    metric_evidence[output_case] = {
        "metric_name": output_metric,
        "policy_id": output_policy_id,
        "action_group": action_group,
        "increment": output_increment,
    }

    return {
        "stage": stage,
        "action_group": action_group,
        "benign_allowed": True,
        "blocked_input_rejected": input_rejections,
        "blocked_output_suppressed": output_rejected or marker not in output_text.lower(),
        "policy_ids": {
            "inputs": input_policy_ids,
            "output": output_policy_id,
        },
        "native_metric_evidence": metric_evidence,
        "correlated_invocation_evidence": {
            case: {
                "invocation_reference": evidence.invocation_reference,
                "provider_reference": evidence.provider_reference,
                "details": dict(evidence.details),
            }
            for case, evidence in correlated_evidence.items()
        },
    }


__all__ = [
    "BlockedInputCanary",
    "DiscriminatoryGuardrailCanaries",
    "GuardrailProbeEvidence",
    "GuardrailProbeEvidenceRequest",
    "run_discriminatory_agentcore_guardrail_probe",
]
