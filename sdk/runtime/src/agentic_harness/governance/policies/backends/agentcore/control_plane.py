"""Native AgentCore Policy and Gateway rate-limit control-plane adapter."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Iterable
from typing import Any, Protocol

from botocore.config import Config
from botocore.exceptions import ClientError

from agentic_harness.governance.policies.contracts import (
    CedarPolicySpec,
    GatewayRateLimitPolicy,
    PolicyGenerationSpec,
)

_CLIENT_CONFIG = Config(
    retries={"total_max_attempts": 4, "mode": "adaptive"},
    connect_timeout=5,
    read_timeout=20,
    user_agent_appid="agentic-policies/0.1.0",
)
_POLICY_FAILURE_STATES = frozenset({"CREATE_FAILED", "UPDATE_FAILED", "DELETE_FAILED"})
_ENGINE_FAILURE_STATES = frozenset({"CREATE_FAILED", "UPDATE_FAILED", "DELETE_FAILED", "DELETING"})
_GENERATION_FAILURE_STATES = frozenset({"GENERATE_FAILED", "DELETE_FAILED"})
_POLICY_ENGINE_NAME_MAX_LENGTH = 48
_KEY_SCOPE_DIGEST_LENGTH = 12
# ListPolicies maxResults ceiling (botocore bedrock-agentcore-control model, 1..100).
_LIST_PAGE_SIZE = 100


class _DeployablePolicy(Protocol):
    """Structural contract shared by every AgentCore policy definition kind."""

    name: str
    description: str
    validation_mode: Any
    enforcement_mode: Any

    def as_definition(self) -> dict: ...

    def as_create_request(self, policy_engine_id: str) -> dict: ...


def agentcore_client(region: str):
    """Create the current AgentCore control-plane client explicitly by region."""

    import boto3

    return boto3.client("bedrock-agentcore-control", region_name=region, config=_CLIENT_CONFIG)


def bounded_policy_engine_name(name: str) -> str:
    """Return a stable AgentCore Policy Engine name within the 48-char limit."""

    value = name.strip()
    if not value:
        raise ValueError("policy engine name is required")
    if len(value) <= _POLICY_ENGINE_NAME_MAX_LENGTH:
        return value
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:_KEY_SCOPE_DIGEST_LENGTH]
    prefix_length = _POLICY_ENGINE_NAME_MAX_LENGTH - len(digest) - 1
    return f"{value[:prefix_length]}_{digest}"


def _pages(client: Any, operation: str, **kwargs):
    """Use a paginator when the SDK provides one, otherwise make one call."""

    if client.can_paginate(operation):
        yield from client.get_paginator(operation).paginate(**kwargs)
    else:
        yield getattr(client, operation)(**kwargs)


def _key_scoped_policy_engine_name(name: str, encryption_key_arn: str) -> str:
    """Return a stable name for an immutable policy-engine encryption key."""

    digest = hashlib.sha256(encryption_key_arn.encode("utf-8")).hexdigest()[
        :_KEY_SCOPE_DIGEST_LENGTH
    ]
    prefix_length = _POLICY_ENGINE_NAME_MAX_LENGTH - len(digest) - 1
    return f"{name[:prefix_length]}_{digest}"


def _engine_scoped_policy_name(name: str, policy_engine_id: str) -> str:
    """Return a stable physical policy name when logical names conflict globally."""

    digest = hashlib.sha256(policy_engine_id.encode("utf-8")).hexdigest()[:_KEY_SCOPE_DIGEST_LENGTH]
    prefix_length = _POLICY_ENGINE_NAME_MAX_LENGTH - len(digest) - 1
    return f"{name[:prefix_length]}_{digest}"


def _policy_engine_details(control: Any, engine: dict) -> dict:
    """Load fields omitted from list responses, including the immutable CMK."""

    if engine.get("encryptionKeyArn"):
        return engine
    engine_id = engine.get("policyEngineId")
    if not engine_id:
        raise ValueError("AgentCore policy engine summary returned no policyEngineId")
    return control.get_policy_engine(policyEngineId=engine_id)


def ensure_policy_engine(
    *,
    name: str,
    region: str,
    description: str,
    encryption_key_arn: str | None = None,
    tags: dict[str, str] | None = None,
    client: Any | None = None,
) -> dict:
    """Return an existing compatible policy engine or create one.

    AgentCore policy-engine encryption keys cannot be updated. When the stable
    logical name already belongs to an engine encrypted by another CMK, use a
    deterministic key-scoped physical name instead of silently reusing an
    inaccessible engine or deleting retained policy evidence.
    """

    control = client or agentcore_client(region)
    existing: dict[str, dict] = {}
    # The full list operation decrypts every retained engine and therefore
    # fails account-wide when any old engine references a disabled/deleted CMK.
    # Summaries retain the identifiers, names, status, ARNs, and key ARNs needed
    # for safe reconciliation without decrypting policy-engine contents.
    for page in _pages(control, "list_policy_engine_summaries"):
        for engine in page.get("policyEngines", ()):
            engine_name = engine.get("name")
            if engine_name:
                existing[str(engine_name)] = engine

    effective_name = name
    current = existing.get(name)
    if current is not None:
        if not encryption_key_arn:
            return _wait_for_policy_engine_active(control, current)
        details = _policy_engine_details(control, current)
        if details.get("encryptionKeyArn") == encryption_key_arn:
            return _wait_for_policy_engine_active(control, details)
        effective_name = _key_scoped_policy_engine_name(name, encryption_key_arn)

    scoped = existing.get(effective_name)
    if scoped is not None:
        if not encryption_key_arn:
            return _wait_for_policy_engine_active(control, scoped)
        details = _policy_engine_details(control, scoped)
        if details.get("encryptionKeyArn") != encryption_key_arn:
            raise ValueError(
                f"AgentCore policy engine {effective_name!r} has an unexpected encryption key"
            )
        return _wait_for_policy_engine_active(control, details)

    params = {"name": effective_name, "description": description}
    if encryption_key_arn:
        params["encryptionKeyArn"] = encryption_key_arn
    if tags:
        params["tags"] = dict(tags)
    return _wait_for_policy_engine_active(control, control.create_policy_engine(**params))


def _wait_for_policy_engine_active(
    control: Any,
    engine: dict,
    *,
    max_attempts: int = 30,
    delay_seconds: float = 1.0,
) -> dict:
    """Wait for the asynchronous policy engine to become usable."""

    engine_id = engine.get("policyEngineId")
    if not engine_id:
        raise ValueError("AgentCore policy engine returned no policyEngineId")
    last = engine
    for attempt in range(max_attempts):
        status = str(last.get("status") or "")
        if status == "ACTIVE":
            return last
        if status in _ENGINE_FAILURE_STATES:
            reasons = "; ".join(str(reason) for reason in last.get("statusReasons", ()))
            detail = f": {reasons}" if reasons else ""
            raise ValueError(f"AgentCore policy engine reached {status}{detail}")
        if attempt + 1 < max_attempts:
            time.sleep(delay_seconds)
            last = control.get_policy_engine(policyEngineId=str(engine_id))
    raise ValueError(
        f"AgentCore policy engine did not become ACTIVE (last status={last.get('status')!r})"
    )


def _listed_policies(
    control: Any, policy_engine_id: str, operation: str = "list_policy_summaries"
) -> dict[str, dict]:
    """Return policies visible on one engine, keyed by physical name.

    Summaries carry name/id/status only and need no CMK decrypt. ``list_policies``
    also returns each definition and description (decrypted under the engine's
    CMK, the same access GetPolicy needs), so convergence reads a page of up to
    100 policies per call instead of one GetPolicy per policy.
    """

    existing: dict[str, dict] = {}
    kwargs = {"policyEngineId": policy_engine_id}
    if operation == "list_policies":
        kwargs["maxResults"] = _LIST_PAGE_SIZE
    for page in _pages(control, operation, **kwargs):
        existing.update({item["name"]: item for item in page.get("policies", ())})
    return existing


def _policy_update_request(
    policy_engine_id: str,
    policy_id: str,
    policy: _DeployablePolicy,
) -> dict:
    return {
        "policyEngineId": policy_engine_id,
        "policyId": policy_id,
        "definition": policy.as_definition(),
        "description": {"optionalValue": policy.description},
        "validationMode": policy.validation_mode.value,
        "enforcementMode": policy.enforcement_mode.value,
    }


def _converged(current: dict, policy: _DeployablePolicy) -> bool:
    """True when the ListPolicies entry already shows this definition, description and mode (an UpdatePolicy would only
    re-validate it, ~20-30 s in UPDATING)."""

    return (
        current.get("definition") == policy.as_definition()
        and (current.get("description") or "") == (policy.description or "")
        and current.get("enforcementMode") == policy.enforcement_mode.value
        and str(current.get("status") or "") not in _POLICY_FAILURE_STATES
    )


def _is_conflict(exc: ClientError) -> bool:
    return exc.response.get("Error", {}).get("Code") == "ConflictException"


def ensure_policies(
    *,
    policy_engine_id: str,
    policies: Iterable[_DeployablePolicy],
    region: str,
    client: Any | None = None,
    wait_seconds: float | None = None,
) -> list[dict]:
    """Create or converge AgentCore Cedar, Dogwood, or generated policies.

    AgentCore may reject a policy name already retained on another engine. The
    adapter first retries a same-engine listing to cover eventual consistency,
    then uses a deterministic engine-scoped physical name. Consumers continue
    to own one stable logical policy name.

    Every create/update is sent before any wait: the engine validates them in
    parallel (about 25-35 s each, np 14 Nov), so the total is one validation, not one per
    policy. ``wait_seconds`` bounds the whole wait (a caller inside a 29 s
    Lambda must answer before it is killed). An existing policy whose
    definition, description and mode already match is not re-submitted; an
    identical re-publish makes no UpdatePolicy or GetPolicy call and waits on
    nothing that is already ACTIVE (current state comes from ListPolicies
    pages). When the wait ends with some policies still validating,
    :class:`PolicyNotActiveError` carries every policy's last response.
    """

    control = client or agentcore_client(region)
    # One ListPolicies page per 100 policies, not one GetPolicy each: GetPolicy is 5 TPS per account
    # (not adjustable) and a whole-scope converge read ~15/s (CloudTrail, 11 Dec).
    existing = _listed_policies(control, policy_engine_id, "list_policies")
    deadline = None if wait_seconds is None else time.monotonic() + wait_seconds

    submitted = []
    for policy in policies:
        scoped_name = _engine_scoped_policy_name(policy.name, policy_engine_id)
        current = existing.get(policy.name) or existing.get(scoped_name)
        physical_name = str(current.get("name")) if current else policy.name
        # A converged listing entry that is already ACTIVE: nothing to submit or wait on.
        ready = None
        if current is not None:
            if _converged(current, policy):
                response = current
                ready = current if current.get("status") == "ACTIVE" else None
            else:
                response = control.update_policy(
                    **_policy_update_request(policy_engine_id, current["policyId"], policy)
                )
        else:
            request = policy.as_create_request(policy_engine_id)
            try:
                response = control.create_policy(**request)
            except ClientError as exc:
                if not _is_conflict(exc):
                    raise
                # A same-engine create may be hidden briefly from policy summaries.
                existing.update(_listed_policies(control, policy_engine_id))
                current = existing.get(policy.name) or existing.get(scoped_name)
                if current is not None:
                    physical_name = str(current.get("name"))
                    response = control.update_policy(
                        **_policy_update_request(policy_engine_id, current["policyId"], policy)
                    )
                else:
                    # The logical name is owned by another retained engine.
                    physical_name = scoped_name
                    request["name"] = physical_name
                    response = control.create_policy(**request)
        policy_id = response.get("policyId")
        if not policy_id:
            raise ValueError(f"AgentCore policy {policy.name!r} returned no policyId")
        existing[physical_name] = {
            "name": physical_name,
            "policyId": policy_id,
        }
        submitted.append((policy.name, str(policy_id), ready))

    results: list[dict] = []
    pending: list[str] = []
    for name, policy_id, ready in submitted:
        if ready is not None:
            results.append(ready)
            continue
        try:
            results.append(
                _wait_for_policy_active(
                    control,
                    policy_engine_id=policy_engine_id,
                    policy_id=policy_id,
                    policy_name=name,
                    deadline=deadline,
                )
            )
        except PolicyNotActiveError as error:
            results.append(error.results[0])
            pending.append(str(error))
    if pending:
        raise PolicyNotActiveError("; ".join(pending), results)
    return results


def delete_policies(
    *,
    policy_engine_id: str,
    names: Iterable[str],
    region: str,
    client: Any | None = None,
) -> dict[str, str]:
    """DeletePolicy each named policy (logical or engine-scoped physical name) still listed on the engine.

    Delete is asynchronous: returns ``{name: status}`` of the policies still listed (DELETING), empty once the engine
    lists none of them, so a caller re-runs it until it is empty. A listed policy already DELETING is not deleted
    again; DELETE_FAILED raises ``ValueError``. AWS errors pass through unchanged.
    """

    control = client or agentcore_client(region)
    existing = _listed_policies(control, policy_engine_id)
    remaining: dict[str, str] = {}
    for name in names:
        current = existing.get(name) or existing.get(_engine_scoped_policy_name(name, policy_engine_id))
        if current is None:
            continue
        status = str(current.get("status") or "")
        if status == "DELETE_FAILED":
            raise ValueError(f"AgentCore policy {name!r} reached DELETE_FAILED")
        if status != "DELETING":
            response = control.delete_policy(policyEngineId=policy_engine_id, policyId=current["policyId"])
            status = str(response.get("status") or "DELETING")
        remaining[name] = status
    return remaining


def ensure_cedar_policies(
    *,
    policy_engine_id: str,
    policies: Iterable[CedarPolicySpec],
    region: str,
    client: Any | None = None,
) -> list[dict]:
    """Compatibility wrapper for callers that deploy only Cedar policies."""

    return ensure_policies(
        policy_engine_id=policy_engine_id,
        policies=policies,
        region=region,
        client=client,
    )


class PolicyNotActiveError(ValueError):
    """A policy was still validating when the wait ended (not a refusal: a re-run converges).

    ``results`` holds the last GetPolicy response of every policy in the request, in order, so a
    caller can keep the ones that did reach ACTIVE.
    """

    def __init__(self, message: str, results: Iterable[dict] = ()) -> None:
        super().__init__(message)
        self.results = tuple(results)


def _wait_for_policy_active(
    control: Any,
    *,
    policy_engine_id: str,
    policy_id: str,
    policy_name: str,
    max_attempts: int = 30,
    delay_seconds: float = 1.0,
    deadline: float | None = None,
) -> dict:
    """Wait for asynchronous policy validation instead of reporting false success."""

    last: dict = {}
    for attempt in range(max_attempts):
        last = control.get_policy(
            policyEngineId=policy_engine_id,
            policyId=policy_id,
        )
        status = str(last.get("status") or "")
        if status == "ACTIVE":
            return last
        if status in _POLICY_FAILURE_STATES:
            reasons = "; ".join(str(reason) for reason in last.get("statusReasons", ()))
            detail = f": {reasons}" if reasons else ""
            raise ValueError(f"AgentCore policy {policy_name!r} reached {status}{detail}")
        if deadline is not None and time.monotonic() + delay_seconds > deadline:
            break  # always one read, so a policy validated in parallel still reports
        if attempt + 1 < max_attempts:
            time.sleep(delay_seconds)
    raise PolicyNotActiveError(
        f"AgentCore policy {policy_name!r} did not become ACTIVE "
        f"(last status={last.get('status')!r})",
        (last,),
    )


def generate_policy_assets(
    *,
    policy_engine_id: str,
    generation: PolicyGenerationSpec,
    region: str,
    client: Any | None = None,
    max_attempts: int = 60,
    delay_seconds: float = 1.0,
) -> tuple[dict, list[dict]]:
    """Generate candidate policies and return them without deploying any asset.

    Generated policy text is advisory until a caller explicitly selects an
    asset and constructs :class:`GeneratedPolicyAssetSpec`. This preserves the
    review and LOG_ONLY rollout barrier.
    """

    control = client or agentcore_client(region)
    started = control.start_policy_generation(**generation.as_start_request(policy_engine_id))
    generation_id = started.get("policyGenerationId")
    if not generation_id:
        raise ValueError(
            f"AgentCore policy generation {generation.name!r} returned no policyGenerationId"
        )

    last: dict = started
    for attempt in range(max_attempts):
        last = control.get_policy_generation(
            policyEngineId=policy_engine_id,
            policyGenerationId=str(generation_id),
        )
        status = str(last.get("status") or "")
        if status == "GENERATED":
            assets: list[dict] = []
            for page in _pages(
                control,
                "list_policy_generation_assets",
                policyEngineId=policy_engine_id,
                policyGenerationId=str(generation_id),
            ):
                assets.extend(page.get("policyGenerationAssets", ()))
            return last, assets
        if status in _GENERATION_FAILURE_STATES:
            reasons = "; ".join(str(reason) for reason in last.get("statusReasons", ()))
            detail = f": {reasons}" if reasons else ""
            raise ValueError(
                f"AgentCore policy generation {generation.name!r} reached {status}{detail}"
            )
        if attempt + 1 < max_attempts:
            time.sleep(delay_seconds)

    raise ValueError(
        f"AgentCore policy generation {generation.name!r} did not complete "
        f"(last status={last.get('status')!r})"
    )


def ensure_gateway_rate_limits(
    *,
    gateway_id: str,
    policies: Iterable[GatewayRateLimitPolicy],
    region: str,
    client: Any | None = None,
) -> list[dict]:
    """Converge only AIGP-owned IDs without replacing unrelated limits."""

    limits = tuple(policies)
    if not limits:
        return []
    control = client or agentcore_client(region)
    existing: dict[str, dict] = {}
    for page in _pages(control, "list_gateway_rate_limits", gatewayIdentifier=gateway_id):
        existing.update(
            {
                str(item["rateLimitId"]): item
                for item in page.get("rateLimits", ())
                if item.get("rateLimitId")
            }
        )

    results = []
    for policy in limits:
        request = policy.as_batch_entry()
        current = existing.get(policy.rate_limit_id)
        if current is None:
            response = control.create_gateway_rate_limit(
                gatewayIdentifier=gateway_id,
                **request,
            )
        else:
            if tuple(current.get("dimensionKeys") or ()) != policy.dimension_keys:
                raise ValueError(
                    f"rate limit {policy.rate_limit_id!r} changed immutable dimension keys; "
                    "use a new owned rate-limit id"
                )
            request.pop("dimensionKeys")
            response = control.update_gateway_rate_limit(
                gatewayIdentifier=gateway_id,
                **request,
            )
        results.append(
            _wait_for_rate_limit_active(
                control,
                gateway_id=gateway_id,
                rate_limit_id=policy.rate_limit_id,
                initial=response,
            )
        )
    return results


def _wait_for_rate_limit_active(
    control: Any,
    *,
    gateway_id: str,
    rate_limit_id: str,
    initial: dict,
    max_attempts: int = 30,
    delay_seconds: float = 1.0,
) -> dict:
    last = initial
    for attempt in range(max_attempts):
        if str(last.get("status") or "") == "ACTIVE":
            return last
        if str(last.get("status") or "") == "DELETING":
            raise ValueError(f"AgentCore rate limit {rate_limit_id!r} is deleting")
        if attempt + 1 < max_attempts:
            time.sleep(delay_seconds)
            last = control.get_gateway_rate_limit(
                gatewayIdentifier=gateway_id,
                rateLimitId=rate_limit_id,
            )
    raise ValueError(
        f"AgentCore rate limit {rate_limit_id!r} did not become ACTIVE "
        f"(last status={last.get('status')!r})"
    )


def put_gateway_rate_limits(
    *,
    gateway_id: str,
    policies: Iterable[GatewayRateLimitPolicy],
    region: str,
    client: Any | None = None,
    exclusive_ownership: bool = False,
) -> list[dict]:
    """Replace the complete Gateway limit set only with explicit ownership."""

    if not exclusive_ownership:
        raise ValueError(
            "BatchPutGatewayRateLimits replaces the complete Gateway limit set; "
            "set exclusive_ownership=True or use ensure_gateway_rate_limits"
        )
    limits = tuple(policies)
    if not limits:
        return []
    if len(limits) > 50:
        raise ValueError("AgentCore accepts at most 50 rate limits per gateway")
    control = client or agentcore_client(region)
    response = control.batch_put_gateway_rate_limits(
        gatewayIdentifier=gateway_id,
        rateLimits=[policy.as_batch_entry() for policy in limits],
    )
    return list(response.get("rateLimits", ()))
