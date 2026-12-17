"""Hub and spoke Gateway policies: publish LOG_ONLY, then switch ACTIVE (CTL-5).

Every scope's set lands on the one shared Gateway policy engine, where forbid
wins over any permit and zero policies permit no tool. The engine is the
validation authority (``FAIL_ON_ANY_FINDINGS``; a policy naming a tool with no
Gateway target fails there, so targets come first, F5.2).

A write is an operation (202): the route checks native limits and records the
desired set as a ``gateway-policies`` job with its durable command, then applies
it with a bounded wait. The engine re-validates each changed policy for longer
than the 29 s API (``ensure_policies`` states the time), so reading the operation re-applies the same
set (``ensure_policies`` converges: an unchanged policy is only read) until every
policy is ACTIVE; then one ``commit_records`` writes the scope's set, its receipt and the finished
job together. A policy change publishes no bundle version (owner decision
2026-12-11): the set binds to the current head, so spokes keep resolving on the
same hub; the receipt's set digest traces it. A rollout of many policies is one call.
AWS errors pass through unchanged (H4).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from collections.abc import Callable, Iterable, Mapping
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal, Protocol

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field, ValidationError

from agentic_harness.core.gateway_policies import (
    GatewayPolicy,
    GatewayPolicySet,
    PolicyLanguage,
    check_engine_limits,
)
from agentic_harness.shared.config.canonical import content_digest
from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.contracts import ConsoleJob, EvidenceProjection, JobState, utc_now

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]
_SCOPE = Field(min_length=1, max_length=512)
# T10.11: every policy change says why; the reason is kept with the change's desired set (its command) and receipt.
_REASON = Field(min_length=3, max_length=1000)
_NAME = r"^[A-Za-z][A-Za-z0-9_]*$"


# The whole engine wait of one request, however many operations it converges (pause + view settle timed out the
# 29 s ConsoleApiFunction, console.yaml Timeout, np run-26 15 Nov); the rest of a validation converges on later reads.
_POLICY_WAIT_SECONDS = 5.0
# GetPolicy, CreatePolicy, UpdatePolicy and ListPolicies are 5 TPS per account, not adjustable (AgentCore quotas);
# a whole-scope converge read one GetPolicy per policy and throttled every pause/restore (r5-b 11 Dec); it now reads
# ListPolicies pages (100 policies each), and this retry stays as the safety net.
_THROTTLE_CODES = frozenset({"ThrottlingException", "TooManyRequestsException"})
_THROTTLE_ATTEMPTS, _THROTTLE_BUDGET_SECONDS, _THROTTLE_FIRST_DELAY = 3, 6.0, 1.0
_LIST_REUSE_SECONDS = 1.0  # the pause view reads the engine; a listing this fresh is reused (5 TPS per account)
LOGGER = logging.getLogger(__name__)
_REQUEST_DEADLINE: ContextVar[float | None] = ContextVar("aigp_policy_wait_deadline", default=None)


def _request_wait() -> float:
    """Seconds left of this request's engine wait; the first engine call of a request starts the budget."""
    deadline = _REQUEST_DEADLINE.get()
    if deadline is None:
        deadline = time.monotonic() + _POLICY_WAIT_SECONDS
        _REQUEST_DEADLINE.set(deadline)
    return min(_POLICY_WAIT_SECONDS, max(0.0, deadline - time.monotonic()))
# An operation still validating after this is failed (bounded); a new write of the same set converges it.
OPERATION_DEADLINE = timedelta(minutes=15)
OPERATION_KIND, OPERATION_COMMAND = "gateway-policies", "aigp.console.gateway-policies.requested"


# One named policy statement.
class PolicyText(ImmutableSchema):
    name: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    language: PolicyLanguage
    statement: str = Field(min_length=35, max_length=10_000)


# Publish policies on the head version they were edited on.
class PublishPolicies(ImmutableSchema):
    scope_ref: str = _SCOPE
    expected_head_version: int = Field(ge=1)
    policies: tuple[PolicyText, ...] = Field(max_length=1000)
    reason: str = _REASON


_DIGEST = Field(pattern=r"^sha256:[0-9a-f]{64}$")


def policy_digest(policy: GatewayPolicy | PolicyText) -> str:
    """The content a shadow test reviewed: language and statement (not the mode, not the bundle head)."""
    return "sha256:" + hashlib.sha256(f"{policy.language.value}\n{policy.statement}".encode()).hexdigest()


# A policy with the digest whose LOG_ONLY decisions were reviewed.
class ShadowTestedPolicy(ImmutableSchema):
    name: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    shadow_tested_digest: str = _DIGEST  # ``policy_digests[name]`` of the view whose LOG_ONLY decisions were reviewed


# Activate shadow-tested policies, with a reason.
class ActivatePolicies(ImmutableSchema):
    scope_ref: str = _SCOPE
    policies: tuple[ShadowTestedPolicy, ...] = Field(min_length=1, max_length=1000)
    reason: str = _REASON


class RemovePolicies(ImmutableSchema):
    """T10.11: delete these policies of the scope from the engine (DeletePolicy) and from its recorded set."""

    scope_ref: str = _SCOPE
    names: tuple[Annotated[str, Field(min_length=1, max_length=48, pattern=_NAME)], ...] = Field(
        min_length=1, max_length=1000)
    reason: str = _REASON


class SetPolicyMode(ImmutableSchema):
    """T10.11: one policy's own enforcement mode (UpdatePolicy enforcementMode); the others keep theirs. ACTIVE needs
    the shadow-tested digest, as ActivatePolicies does. The engine mode is not set here (T10.13)."""

    scope_ref: str = _SCOPE
    name: str = Field(min_length=1, max_length=48, pattern=_NAME)
    enforcement_mode: Literal["LOG_ONLY", "ACTIVE"]
    shadow_tested_digest: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")
    reason: str = _REASON


# The scope's policies, their digests and the engine mode.
class GatewayPolicyView(ImmutableSchema):
    scope_ref: str = _SCOPE
    head_version: int = Field(ge=1)
    # The profile's engine mode (hardening.toml policy_engine_mode); LOG_ONLY applies no decision.
    engine_mode: Literal["LOG_ONLY", "ENFORCE"]
    policies: tuple[GatewayPolicy, ...] = ()
    policy_digests: dict[str, str] = Field(default_factory=dict)  # name -> policy_digest, for ActivatePolicies
    pending_operation_ref: str | None = None  # a write still converging; read it before the next write


class GatewayPolicyOwners(ImmutableSchema):
    """Per policy name, the scope_ref whose recorded set holds it (hub, spoke or application-environment)."""

    owners: dict[str, str]


class GatewayPolicyOperation(ImmutableSchema):
    """One policy write: ``running`` until every policy is ACTIVE on the engine, then ``succeeded`` (committed)."""

    operation_ref: str
    scope_ref: str = _SCOPE
    state: JobState
    # Engine status by policy name while running (CREATING, UPDATING, ACTIVE, ...); all ACTIVE once succeeded.
    statuses: dict[str, str] = Field(default_factory=dict)
    head_version: int | None = None  # the scope's current head once succeeded
    failure: str | None = None


class GatewayPolicyEngine(Protocol):
    """Applies a policy set to the Gateway policy engine."""
    mode: str

    def apply(self, policies: tuple[GatewayPolicy, ...], *, wait_seconds: float,
              remove: tuple[str, ...] = ()) -> dict[str, str]:
        """Create or converge each policy and delete each ``remove`` name; return each policy's ARN by name. Raise
        ``PolicyNotActiveError`` while any is still validating or deleting, and the AWS error unchanged."""

    def listed(self, names: Iterable[str]) -> dict[str, dict]:
        """The engine's own ListPolicies entry (status, enforcementMode, definition) of each of ``names`` it holds,
        keyed by logical name; the AWS error unchanged."""


class AgentCorePolicyEngine:
    """The SDK ``ensure_policies`` adapter on the shared Gateway's engine."""

    def __init__(self, *, engine_arn: str, mode: str, region: str, client=None, sleep=time.sleep) -> None:
        self.mode, self._engine_id, self._region, self._client = mode, engine_arn.rsplit("/", 1)[1], region, client
        self._sleep, self._listing = sleep, None  # _listing: (monotonic time, ListPolicies entries by name)

    def apply(self, policies, *, wait_seconds=_POLICY_WAIT_SECONDS, remove=()):
        """``_converge`` with a bounded retry of throttling only (attempts and a total time budget); every other
        AWS error, and the last throttle, is raised unchanged. A converge is idempotent, so a retry is safe."""
        self._listing = None  # a write changes what the engine lists
        return self._retrying(lambda: self._converge(policies, wait_seconds=wait_seconds, remove=remove))

    def listed(self, names):
        """ListPolicies pages (#813: 100 policies a call, 5 TPS per account), at most one listing per
        ``_LIST_REUSE_SECONDS`` per container, so a polled view adds about one call a second at most."""
        from agentic_harness.governance.policies.backends.agentcore.control_plane import (
            _engine_scoped_policy_name,
            _listed_policies,
        )

        if self._listing is None or time.monotonic() - self._listing[0] >= _LIST_REUSE_SECONDS:
            listing = self._retrying(lambda: _listed_policies(self._client, self._engine_id, "list_policies"))
            self._listing = (time.monotonic(), listing)
        listing = self._listing[1]
        found = {name: listing.get(name) or listing.get(_engine_scoped_policy_name(name, self._engine_id))
                 for name in names}
        return {name: entry for name, entry in found.items() if entry is not None}

    def _retrying(self, call):
        if self._client is None:  # one client per engine, so its adaptive retry bucket learns across requests
            from agentic_harness.governance.policies.backends.agentcore.control_plane import (
                agentcore_client,
            )

            self._client = agentcore_client(self._region)
        started, delay = time.monotonic(), _THROTTLE_FIRST_DELAY
        for attempt in range(1, _THROTTLE_ATTEMPTS + 1):
            try:
                return call()
            except ClientError as error:
                code = error.response.get("Error", {}).get("Code")
                spent = time.monotonic() - started
                if (code not in _THROTTLE_CODES or attempt == _THROTTLE_ATTEMPTS
                        or spent + delay > _THROTTLE_BUDGET_SECONDS):
                    raise
                LOGGER.warning("AgentCore Policy throttled; retrying", extra={
                    "event": "aigp.gateway_policies.throttle_retry", "aws_error_code": code, "attempt": attempt,
                    "delay_seconds": delay, "request_id": error.response.get("ResponseMetadata", {}).get("RequestId")})
                self._sleep(delay)
                delay *= 2
        raise AssertionError("unreachable")  # the loop returns or raises

    def _converge(self, policies, *, wait_seconds, remove):
        from agentic_harness.governance.policies.backends.agentcore.control_plane import (
            PolicyNotActiveError,
            delete_policies,
            ensure_policies,
        )
        from agentic_harness.governance.policies.contracts import (
            CedarPolicySpec,
            DogwoodPolicySpec,
            PolicyEnforcementMode,
            PolicyValidationMode,
        )

        # A pause forbid is meant to deny every call of its clients, so the native "Overly Restrictive" finding is
        # its purpose, not a defect (CREATE_FAILED live 15 Nov); every other policy keeps FAIL_ON_ANY_FINDINGS.
        specs = [(CedarPolicySpec if item.language is PolicyLanguage.CEDAR else DogwoodPolicySpec)(
            name=item.name, statement=item.statement,
            enforcement_mode=PolicyEnforcementMode(item.enforcement_mode),
            **({"validation_mode": PolicyValidationMode.IGNORE_ALL_FINDINGS} if is_pause_forbid(item) else {}))
            for item in policies]
        results = ensure_policies(policy_engine_id=self._engine_id, policies=specs, region=self._region,
                                  client=self._client, wait_seconds=wait_seconds)
        if remove and (deleting := delete_policies(policy_engine_id=self._engine_id, names=remove,
                                                   region=self._region, client=self._client)):
            # Delete is asynchronous: the next read of the operation re-checks until the engine lists none of them.
            raise PolicyNotActiveError(f"still deleting: {deleting}",
                                       [*results, *({"name": name, "status": status} for name, status in deleting.items())])
        return {item.name: str(result.get("policyArn", "")) for item, result in zip(policies, results, strict=True)}


PAUSE_PREFIX = "pause_"


def is_pause_forbid(policy: PolicyText) -> bool:
    """An Executor pause, revoke or disable forbid (``pause_forbid_policy``)."""
    return policy.name.startswith(PAUSE_PREFIX) and policy.statement.startswith("forbid")


def _permit_name(tool: str, prefix: str = "permit_") -> str:
    """``<prefix><tool>`` within the 48-character PolicyText cap; a longer name keeps a prefix and a stable digest."""
    name = prefix + re.sub(r"[^A-Za-z0-9]", "_", tool)
    if len(name) <= 48:
        return name
    return f"{name[:37]}_{hashlib.sha256(tool.encode()).hexdigest()[:10]}"


# Gateway Cedar action names by target type (policy-scope.html "Action names by target type"): an MCP tool is
# <target>___<tool> and an AgentCore Runtime target <target>___POST:/invocations. A model route is permitted as its
# target's action group (policy-scope.html "Multiple actions": ``action in AgentCore::Action::"<TargetName>"``), so no
# per-operation path string is guessed (blueprints/governance/policies/BEST_PRACTICES.md: action groups for inference).
RUNTIME_ACTION = "POST:/invocations"


def gateway_fallbacks(rules: Iterable[Mapping[str, Any]]) -> dict[str, tuple[str, ...]]:
    """primary target -> its fallback targets, in order, from the live Gateway rules (ListGatewayRules items:
    ``routeToTarget.staticRoute.targetName`` and its ``fallback.targetFallback[].targetName``,
    gateway-rules-fallback.html). The routing rule owns the chain; a target is never derived from a name."""
    chains: dict[str, list[str]] = {}
    for rule in rules:
        for action in rule.get("actions") or ():
            route = (action.get("routeToTarget") or {}).get("staticRoute") or {}
            if route.get("targetName"):
                chain = chains.setdefault(route["targetName"], [])
                chain += [item["targetName"] for item in (route.get("fallback") or {}).get("targetFallback") or ()
                          if item.get("targetName") and item["targetName"] not in chain]
    return {primary: tuple(chain) for primary, chain in chains.items()}


def client_tool_permits(configuration: Mapping[str, Any], target_names: Iterable[str], *,
                        model_routes: bool = False, fallbacks: Mapping[str, Iterable[str]] | None = None,
                        ) -> tuple[tuple[PolicyText, ...], tuple[str, ...]]:
    """(permits, skipped): one Cedar permit per Gateway action an approved client identity may call, from the
    approved configuration, for each route whose Gateway target is in ``target_names`` (the live ListGatewayTargets
    names); ``skipped`` names the routes whose target does not exist, since the engine refuses a policy naming an
    action with no target (F5.2).

    The engine denies by default, so a route with no permit is refused under ENFORCE (and logged as denied under
    LOG_ONLY). Tool routes (``<target>___<tool>``) and, with ``model_routes``, model routes (the action group of
    their primary target and of each fallback target ``fallbacks`` names for it: ``gateway_fallbacks`` over the live
    Gateway rules) are the agent client's: the Runtime calls them with its M2M token, whose ``sub`` is the client ID
    (the OAuthUser entity, matched exactly). Runtime routes (``RUNTIME_ACTION``) are the client's: the user's Console
    token, whose ``sub`` is the user, so its ``client_id`` claim tag is matched exactly. Names derive from the
    action, so a re-run converges.
    """
    from agentic_harness.governance.policies.authorization.cedar.rendering import (
        gateway_action_group_cedar_policy,
        gateway_cedar_policy,
    )
    from agentic_harness.governance.policies.contracts import CedarPrincipalType

    gateway = configuration.get("shared_gateway") or {}
    targets, chains = set(target_names), dict(fallbacks or {})
    # (action or action group, claim, is a group) -> exact principal IDs
    principals: dict[tuple[str, str | None, bool], set[str]] = {}
    skipped: set[str] = set()

    def grant(route: str, target: str, action: str, principal: str, claim: str | None = None,
              group: bool = False) -> None:
        if target in targets:
            principals.setdefault((action, claim, group), set()).add(principal)
        else:
            skipped.add(route)

    for client in gateway.get("clients") or ():
        agent = client.get("agent_client") or {}
        routes = {tool["name"]: tool for tool in client["tools"]}
        for name in agent.get("tools") or ():
            route = routes[name]
            if route["route_kind"] == "tool":
                grant(name, name.split("___", 1)[0], name, agent["client_id"])
            elif route["route_kind"] == "model" and model_routes:
                for target in (route["target_id"], *chains.get(route["target_id"], ())):
                    grant(name, target, target, agent["client_id"], group=True)
        for route in client["tools"]:
            if route["route_kind"] == "a2a":
                grant(route["name"], route["target_id"], f"{route['target_id']}___{RUNTIME_ACTION}",
                      client["client_id"], "client_id")

    def render(action, claim, group, clients):
        common = {"name": _permit_name(action), "gateway_arn": gateway["gateway_arn"],
                  "principal_type": CedarPrincipalType.OAUTH, "principal_id_patterns": tuple(sorted(clients))}
        if group:
            return gateway_action_group_cedar_policy(action_group=action, **common)
        return gateway_cedar_policy(actions=(action,), principal_claim=claim, **common)

    permits = tuple(PolicyText(name=spec.name, language=PolicyLanguage.CEDAR, statement=spec.statement) for spec in (
        render(*key, clients) for key, clients in sorted(principals.items(), key=lambda item: item[0][0])))
    return permits, tuple(sorted(skipped))


def tool_rate_limit_policy(configuration: Mapping[str, Any], tool: str, target_names: Iterable[str],
                           limit: int, application_ref: str) -> PolicyText:
    """A Dogwood temporal ``count`` forbid on one approved agent tool route of one use case: at most ``limit`` calls
    per conversation (policy session) per hour (CTL-7, DR18; 1h is within the 24 h temporal window quota,
    policy-temporal.html). ``limit`` is the use case's own value (its approved record's tool_calls_per_hour, T10.7), never a
    platform default. Its temporal evaluation also proves the policy session reached the Runtime -> Gateway hop
    (np_acceptance ``policy-session``). Published like every policy (new text starts LOG_ONLY). Only a tool the
    approved agent client of ``application_ref`` may call whose Gateway target is in ``target_names`` (the live
    ListGatewayTargets names).
    """
    if type(limit) is not int or not 1 <= limit <= 100_000:
        raise ValueError("tool_calls_per_hour is a whole number of calls between 1 and 100000")
    gateway = configuration.get("shared_gateway") or {}
    approved = {name for client in gateway.get("clients") or () if client.get("application_ref") == application_ref
                for name in (client.get("agent_client") or {}).get("tools") or ()
                if {item["name"]: item["route_kind"] for item in client["tools"]}.get(name) == "tool"}
    if tool not in approved or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", tool):
        raise ValueError(f"{tool!r} is not an approved agent tool route")
    if tool.split("___", 1)[0] not in set(target_names):
        raise ValueError(f"{tool!r} has no Gateway target: the engine refuses a policy naming it")
    arn = gateway["gateway_arn"]
    if not re.fullmatch(r"arn:aws[a-z-]*:bedrock-agentcore:[a-z0-9-]+:\d{12}:gateway/[A-Za-z0-9_-]+", arn):
        raise ValueError("the approved configuration's gateway_arn is not a Gateway ARN")
    from agentic_harness.governance.policies.contracts import CedarPrincipalType

    action = f'AgentCore::Action::"{tool}"'
    # The CUSTOM_JWT Gateway's callers are OAuthUser; an unscoped principal never installed on np (DR38, 15 Nov).
    statement = (
        "forbid (\n"
        f"    principal is {CedarPrincipalType.OAUTH.value},\n"
        f"    action == {action},\n"
        f'    resource == AgentCore::Gateway::"{arn}"\n'
        ")\n"
        "when temporal {\n"
        "    exists (n: Long).\n"
        "    (count for (t: Timepoint).\n"
        f"        where (formerly within 1h ({action}::request{{ eventResource: resource }} && tp(t)))) == n\n"
        f"    && n > {limit}\n"
        "};")
    return PolicyText(name=_permit_name(tool, "tool_rate_limit_"), language=PolicyLanguage.DOGWOOD,
                      statement=statement)


# Guardrails in policy (policy-guardrails-in-policies.html, read 2026-11-14): the Regions that support it and the
# categories each guardrail type accepts; a category outside these fails validation on the engine.
GUARDRAILS_IN_POLICY_REGIONS = frozenset({"us-east-1", "us-east-2", "us-west-2", "ap-southeast-2", "ap-northeast-1",
                                          "eu-west-2", "eu-north-1"})
GUARDRAIL_CATEGORIES = {
    "ContentFilter": frozenset({"VIOLENCE", "HATE", "SEXUAL", "MISCONDUCT", "INSULTS"}),
    "PromptAttack": frozenset({"JAILBREAK", "PROMPT_INJECTION", "PROMPT_LEAKAGE"}),
    "SensitiveInformation": frozenset({
        "ADDRESS", "AGE", "NAME", "EMAIL", "PHONE", "USERNAME", "PASSWORD", "PIN", "DRIVER_ID", "LICENSE_PLATE",
        "VEHICLE_IDENTIFICATION_NUMBER", "CREDIT_DEBIT_CARD_NUMBER", "CREDIT_DEBIT_CARD_CVV",
        "CREDIT_DEBIT_CARD_EXPIRY", "US_BANK_ACCOUNT_NUMBER", "US_BANK_ROUTING_NUMBER",
        "INTERNATIONAL_BANK_ACCOUNT_NUMBER", "SWIFT_CODE", "US_SOCIAL_SECURITY_NUMBER", "US_PASSPORT_NUMBER",
        "US_INDIVIDUAL_TAX_IDENTIFICATION_NUMBER", "CA_SOCIAL_INSURANCE_NUMBER", "CA_HEALTH_NUMBER",
        "UK_NATIONAL_INSURANCE_NUMBER", "UK_NATIONAL_HEALTH_SERVICE_NUMBER", "UK_UNIQUE_TAXPAYER_REFERENCE_NUMBER",
        "AWS_ACCESS_KEY", "AWS_SECRET_KEY", "IP_ADDRESS", "MAC_ADDRESS", "URL"}),
}
GUARDRAIL_SCORES = ("0.0", "0.2", "0.4", "0.6", "0.8", "1.0")  # the discrete scores a guardrail returns


def runtime_guardrail_policies(configuration: Mapping[str, Any], guardrail: Mapping[str, Any] | None,
                               target_names: Iterable[str]) -> tuple[PolicyText, ...]:
    """DR18: one guardrail forbid per approved AgentCore Runtime route whose Gateway target exists, from the hub
    file's optional ``guardrail_policy`` ``{type, categories, threshold}``; none when it is absent. The forbid reads
    the request's ``prompt`` and denies when the highest category score is above the threshold; the client's Runtime
    permit is its companion (a lone guardrail forbid is "Overly Restrictive"). Model routes keep ApplyGuardrail in the
    interceptor (their inference path has no documented guardrail action)."""
    if guardrail is None:
        return ()
    kind, categories, threshold = guardrail.get("type"), guardrail.get("categories"), guardrail.get("threshold")
    if set(guardrail) != {"type", "categories", "threshold"} or kind not in GUARDRAIL_CATEGORIES:
        raise ValueError(f"guardrail_policy is {{type, categories, threshold}}; type is one of "
                         f"{sorted(GUARDRAIL_CATEGORIES)}")
    if not isinstance(categories, list) or not categories or not set(categories) <= GUARDRAIL_CATEGORIES[kind] \
            or len(set(categories)) != len(categories):
        raise ValueError(f"guardrail_policy categories are distinct {kind} categories: "
                         f"{sorted(GUARDRAIL_CATEGORIES[kind])}")
    if threshold not in GUARDRAIL_SCORES:
        raise ValueError(f"guardrail_policy threshold is one of {GUARDRAIL_SCORES} (a string)")
    gateway = configuration.get("shared_gateway") or {}
    targets = set(target_names)
    runtime = sorted({tool["target_id"] for client in gateway.get("clients") or () for tool in client["tools"]
                      if tool.get("route_kind") == "a2a" and tool["target_id"] in targets})
    checks = ", ".join(json.dumps(item) for item in categories)
    return tuple(PolicyText(name=_permit_name(target, "guardrail_"), language=PolicyLanguage.CEDAR, statement=(
        "forbid (\n"
        "    principal,\n"
        f'    action == AgentCore::Action::"{target}___{RUNTIME_ACTION}",\n'
        f'    resource == AgentCore::Gateway::"{gateway["gateway_arn"]}"\n'
        ")\n"
        "when guardrails {\n"
        f"    BedrockGuardrails::{kind}([{checks}], [context.input.prompt])\n"
        f'    .maxConfidenceScore().greaterThan(decimal("{threshold}"))\n'
        "};")) for target in runtime)


def is_rendered(policy: PolicyText, configuration: Mapping[str, Any], target_names: Iterable[str],
                fallbacks: Mapping[str, Iterable[str]] | None = None) -> bool:
    """S2: is ``policy`` exactly what an AIGP generator renders from the approved configuration and the live Gateway
    (target names, fallback chains)? Permits: ``client_tool_permits``, so a permit grants only an approved route.
    Forbids: ``tool_rate_limit_policy`` and ``runtime_guardrail_policies``, their own parameters (tool, limit,
    guardrail) read back from the text and re-rendered, so only the generator's shape passes. Pause forbids go through
    ``GatewayPolicyService.emergency``, never this route. Anything else is free text."""
    targets = tuple(target_names)
    key = (policy.name, policy.language, policy.statement)
    candidates = [*client_tool_permits(configuration, targets)[0],
                  *client_tool_permits(configuration, targets, model_routes=True, fallbacks=fallbacks)[0]]
    statement = policy.statement
    try:
        if policy.language is PolicyLanguage.DOGWOOD and (
                found := re.search(r'action == AgentCore::Action::"([^"]+)",[\s\S]*&& n > (\d+)\n\};$', statement)):
            owners = {client.get("application_ref") for client in
                      (configuration.get("shared_gateway") or {}).get("clients") or ()
                      if found[1] in (client.get("agent_client") or {}).get("tools") or ()}
            candidates += [tool_rate_limit_policy(configuration, found[1], targets, int(found[2]), owner)
                           for owner in owners if owner]
        elif found := re.search(r"BedrockGuardrails::(\w+)\((\[[^\]]*\]), \[context\.input\.prompt\]\)\n"
                                r'    \.maxConfidenceScore\(\)\.greaterThan\(decimal\("([0-9.]+)"\)\)', statement):
            candidates += runtime_guardrail_policies(configuration, {
                "type": found[1], "categories": json.loads(found[2]), "threshold": found[3]}, targets)
    except (ValueError, TypeError):  # parameters the generator refuses (bad JSON, unknown tool or category)
        pass
    return key in {(item.name, item.language, item.statement) for item in candidates}


def rendered_check_from_environment(environ=None):
    """The hosted S2 check: the approved configuration the interceptors read and the live Gateway's targets and
    rules (the same inputs ``use_case_kit`` renders from). Returns the names in ``policies`` that are not rendered."""
    environ = os.environ if environ is None else environ

    def free_text(policies: tuple[PolicyText, ...]) -> list[str]:
        import boto3

        from agentic_harness.shared.aws import sdk_config
        from aigp_console_api.providers.aws.platform_onboarding import load_configuration

        shared = load_configuration(environ=environ).shared_gateway
        if shared is None:
            raise HTTPException(503, "The approved configuration has no shared Gateway; nothing was published.")
        configuration = {"shared_gateway": shared.model_dump(mode="json")}
        gateway_id = configuration["shared_gateway"]["gateway_arn"].rsplit("/", 1)[1]
        control = boto3.client("bedrock-agentcore-control", region_name=environ["AWS_REGION"],
                               config=sdk_config(connect_timeout=3, read_timeout=5, max_attempts=2))
        targets = [item["name"] for page in control.get_paginator("list_gateway_targets").paginate(
            gatewayIdentifier=gateway_id) for item in page.get("items", ())]
        rules = [rule for page in control.get_paginator("list_gateway_rules").paginate(
            gatewayIdentifier=gateway_id) for rule in page.get("gatewayRules", ())]
        fallbacks = gateway_fallbacks(rules)
        return [item.name for item in policies if not is_rendered(item, configuration, targets, fallbacks)]

    return free_text


def _cedar_datetime(value: datetime) -> str:
    return f'datetime("{value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}")'


def pause_forbid_policy(gateway: Mapping[str, Any], *, routing_scope: str, target_ref: str,
                        expires_at: datetime) -> PolicyText:
    """DR18: the Cedar forbid of an Executor pause, credential revoke (``*``: every action of the use case's clients)
    or route disable (``target_ref``: that one route), until ``expires_at`` (``context.system.now``,
    example-policies-time-based.html). The clients are matched on the ``client_id`` claim tag, which a Cognito access
    token carries for the user and the machine hop alike, so the binding client and its agent client are both
    stopped. A forbid wins over every permit. ``gateway`` is the approved configuration's ``shared_gateway``."""
    clients = [item for item in gateway.get("clients") or () if item["scope_ref"] == routing_scope]
    if not clients:
        raise ValueError(f"no approved Gateway client is in {routing_scope}")
    arn = gateway["gateway_arn"]
    if not re.fullmatch(r"arn:aws[a-z-]*:bedrock-agentcore:[a-z0-9-]+:\d{12}:gateway/[A-Za-z0-9_-]+", arn):
        raise ValueError("the approved configuration's gateway_arn is not a Gateway ARN")
    ids = sorted({client_id for client in clients for client_id in
                  (client["client_id"], (client.get("agent_client") or {}).get("client_id")) if client_id})
    if target_ref == "*":
        action = "action"  # any action: the scope is a type check on the resource (policy-scope.html)
    else:
        route = next((tool for client in clients for tool in client["tools"] if tool["name"] == target_ref), None)
        if route is None:
            raise ValueError(f"{target_ref!r} is not an approved route of {routing_scope}")
        kind = route.get("route_kind", "tool")
        action = (f'action == AgentCore::Action::"{route["name"]}"' if kind == "tool" else
                  f'action == AgentCore::Action::"{route["target_id"]}___{RUNTIME_ACTION}"' if kind == "a2a" else
                  f'action in AgentCore::Action::"{route["target_id"]}"')  # a model route: its target's action group
    # Always the one Gateway: a type-only resource makes it an admin-scope policy (ManageAdminPolicy, live 15 Nov).
    resource = f'resource == AgentCore::Gateway::"{arn}"'
    matched = " || ".join(f'principal.getTag("client_id") == {json.dumps(item)}' for item in ids)
    statement = (
        "forbid (\n"
        "    principal,\n"
        f"    {action},\n"
        f"    {resource}\n"
        ")\n"
        "when {\n"
        f"    context.system.now < {_cedar_datetime(expires_at)} &&\n"
        '    principal.hasTag("client_id") &&\n'
        f"    ({matched})\n"
        "};")
    return PolicyText(name=_permit_name(f"{routing_scope}:{target_ref}", PAUSE_PREFIX), language=PolicyLanguage.CEDAR,
                      statement=statement)


_EXPIRY = re.compile(r'context\.system\.now < datetime\("([0-9:TZ-]+)"\)')


def _may_enforce(entry: Mapping[str, Any], now: datetime) -> bool:
    """False only when a ListPolicies entry provably denies nothing; any other status (validating, UPDATE_FAILED with
    the old version still live, unknown) may still enforce."""
    status, mode = entry.get("status"), entry.get("enforcementMode")
    if status == "CREATE_FAILED":
        return False  # never created, so never enforced
    if status != "ACTIVE":
        return True
    if mode != "ACTIVE":
        return False
    expiry = _EXPIRY.search(str((entry.get("definition") or {}).get("cedar", {}).get("statement", "")))
    return expiry is None or datetime.strptime(expiry[1], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC) > now


class PauseForbids:
    """The Executor's pause, revoke and disable as Cedar forbids on the shared engine (DR18, owner decision
    2026-11-14): published ACTIVE at once, since a forbid only removes access; restore sets the forbid LOG_ONLY with
    an expiry in the past (the engine has no delete in this path). The forbid lives in the scope that holds the
    clients' permits."""

    def __init__(self, service: GatewayPolicyService, gateway, clock=None) -> None:
        self._service, self._gateway = service, gateway  # gateway(): the approved configuration's shared_gateway
        self._clock = clock or (lambda: datetime.now(UTC))

    def apply(self, *, routing_scope: str, target_ref: str, expires_at: datetime, actor: str) -> str:
        """Apply the pause forbid and return its operation ref; 409 when the engine is LOG_ONLY."""
        if self._service.engine_mode() != "ENFORCE":
            raise HTTPException(409, "The Gateway policy engine is LOG_ONLY, so a forbid applies no decision; "
                                     "nothing was paused.")
        policy = self._policy(routing_scope, target_ref, expires_at)
        return self._service.emergency(self._scope(policy), policy, active=True, actor=actor).operation_ref

    def lift(self, *, routing_scope: str, target_ref: str, actor: str) -> str | None:
        """Lift the pause forbid and return its operation ref; None when no forbid was applied."""
        policy = self._policy(routing_scope, target_ref, self._clock() - timedelta(seconds=1))
        # A pause still applying is not in the committed set yet: lifting "nothing" would leave it to land ACTIVE
        # after the restore (np run-24, 15 Nov). Settle it first; refuse while it is still running.
        mode, latest = self._service.forbid_state(policy.name)
        if latest is not None and latest.state is JobState.RUNNING:
            raise HTTPException(409, {"message": "The pause forbid is still being applied; retry the restore once "
                                                 "its operation settles.", "operation_ref": latest.operation_ref})
        scope = self._service.scope_of(policy.name)
        if scope is None:
            return None  # never paused through a forbid (or its pause failed): nothing to lift
        return self._service.emergency(scope, policy, active=False, actor=actor).operation_ref

    def state(self, *, routing_scope: str, target_ref: str) -> tuple[str | None, GatewayPolicyOperation | None]:
        """The committed mode of the target's forbid (ACTIVE, LOG_ONLY or None) and its latest operation."""
        name = pause_forbid_policy(self._gateway(), routing_scope=routing_scope, target_ref=target_ref,
                                   expires_at=self._clock()).name
        return self._service.forbid_state(name)

    def engine_active(self, *, routing_scope: str) -> tuple[str, ...]:
        """Every target of ``routing_scope`` ("*" and each approved route) whose forbid the engine itself may still
        enforce, whatever the committed set or the override record says (np r5-c 11 Dec: a lost update re-armed the
        ``*`` forbid ACTIVE under a RESTORE record and the view showed nothing blocking). Fail closed: only an ACTIVE
        LOG_ONLY entry, a CREATE_FAILED one, or an ACTIVE one past its expiry holds nothing."""
        return tuple(sorted(self.engine_state(routing_scope=routing_scope)))

    def engine_state(self, *, routing_scope: str) -> dict[str, dict[str, str | None]]:
        """``engine_active``'s targets with their ListPolicies ``status`` and ``mode`` (enforcementMode), so a reader
        tells a forbid UPDATING towards LOG_ONLY (a restore settling, np r5-d 11 Dec) from one ACTIVE and enforcing."""
        clients = [item for item in self._gateway().get("clients") or () if item["scope_ref"] == routing_scope]
        targets = {"*", *(tool["name"] for client in clients for tool in client["tools"])}
        names = {_permit_name(f"{routing_scope}:{target}", PAUSE_PREFIX): target for target in targets}
        listed = self._service.engine_policies(tuple(names))
        return {names[name]: {"status": entry.get("status"), "mode": entry.get("enforcementMode")}
                for name, entry in sorted(listed.items()) if _may_enforce(entry, self._clock())}

    def _policy(self, routing_scope, target_ref, expires_at) -> PolicyText:
        try:
            return pause_forbid_policy(self._gateway(), routing_scope=routing_scope, target_ref=target_ref,
                                       expires_at=expires_at)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    def _scope(self, policy: PolicyText) -> str:
        if owner := self._service.scope_of(policy.name):
            return owner
        clients = set(re.findall(r'== "([A-Za-z0-9]+)"', policy.statement))
        scopes = self._service.scopes_naming(clients)
        if len(scopes) != 1:
            raise HTTPException(409, "The paused clients' permits are in "
                                     f"{len(scopes)} policy scopes, so the forbid has no single home: {scopes}")
        return scopes[0]


def pause_forbids_from_environment(service: GatewayPolicyService, environ=None) -> PauseForbids | None:
    """None without a Gateway policy engine (local development records the override only)."""
    if not service.configured():
        return None

    def gateway():
        from aigp_console_api.providers.aws.platform_onboarding import load_configuration

        shared = load_configuration(environ=environ).shared_gateway
        if shared is None:
            raise HTTPException(503, "The approved configuration has no shared Gateway; nothing was paused.")
        return shared.model_dump(mode="json")

    return PauseForbids(service, gateway)


def policy_engine_from_environment(environ=None) -> GatewayPolicyEngine | None:
    """``AIGP_POLICY_ENGINE`` is "<profile mode> <engine ARN>"; no ARN publishes no Gateway policy."""
    environ = os.environ if environ is None else environ
    mode, _, arn = environ.get("AIGP_POLICY_ENGINE", "").strip().partition(" ")
    if not arn:
        return None
    if mode not in {"LOG_ONLY", "ENFORCE"} or not environ.get("AWS_REGION"):
        raise RuntimeError("AIGP_POLICY_ENGINE needs the profile mode (LOG_ONLY or ENFORCE) and AWS_REGION")
    return AgentCorePolicyEngine(engine_arn=arn, mode=mode, region=environ["AWS_REGION"])


def policy_service_from_environment(state, environ=None) -> GatewayPolicyService:
    """The policy service wired from the environment."""
    from aigp_console_api.control_bundles import publisher_from_environment
    from aigp_console_api.use_case_registry import RecordReader

    # The same key rule as main.py's publisher: the platform key plus the registry records' keys (T8.5b).
    return GatewayPolicyService(state, engine=policy_engine_from_environment(environ),
                                publisher=publisher_from_environment(environ, record_keys=RecordReader(state).key_arns),
                                free_text=rendered_check_from_environment(environ))


def _aws_error(error) -> HTTPException:
    """Pass an AWS refusal through unchanged with its request ID."""
    response = getattr(error, "response", {})
    if not isinstance(error, ClientError):  # ensure_policies raises ValueError with the native statusReasons
        return HTTPException(422, str(error))
    details = response.get("Error", {})
    metadata = response.get("ResponseMetadata", {})
    return HTTPException(metadata.get("HTTPStatusCode", 502), {
        "aws_error_code": details.get("Code"), "message": details.get("Message"),
        "request_id": metadata.get("RequestId")})


class GatewayPolicyService:
    """Publishes and activates Gateway policies for a scope."""
    def __init__(self, state, *, engine: GatewayPolicyEngine | None, publisher, free_text=None) -> None:
        # free_text(policies) -> the names not rendered by an AIGP generator (S2); None refuses every publish.
        self._state, self._engine, self._publisher, self._free_text = state, engine, publisher, free_text

    def view(self, scope_ref: str) -> GatewayPolicyView:
        """The scope's policy view, or 404 without a published bundle."""
        head = self._state.control_bundle_heads.get(scope_ref)
        if head is None:
            raise HTTPException(404, "This scope has no published control bundle.")
        current = self._state.gateway_policy_sets.get(scope_ref)
        policies = current.policies if current else ()
        pending = self._pending(scope_ref)
        return GatewayPolicyView(scope_ref=scope_ref, head_version=head.version, engine_mode=self._ready().mode,
                                 policies=policies, policy_digests={item.name: policy_digest(item) for item in policies},
                                 pending_operation_ref=pending.job_ref if pending else None)

    def configured(self) -> bool:
        """Whether an engine and a publisher are wired."""
        return self._engine is not None and self._publisher is not None

    def engine_mode(self) -> str:
        """The engine's mode (ENFORCE or LOG_ONLY)."""
        return self._ready().mode

    def scope_of(self, name: str) -> str | None:
        """The scope whose set holds a policy of that name (a name belongs to one scope on the shared engine)."""
        return next((scope for scope, value in self._state.gateway_policy_sets.items()
                     if any(item.name == name for item in value.policies)), None)

    def forbid_state(self, name: str) -> tuple[str | None, GatewayPolicyOperation | None]:
        """The committed enforcement mode of policy ``name`` (None when no set holds it) and the view of the newest
        operation that writes it, converged first so a write nobody re-read cannot stay RUNNING forever."""
        jobs = [job for job in self._state.jobs.values() if job.kind == OPERATION_KIND and name in self._names(job)]
        latest = max(jobs, key=lambda job: job.created_at, default=None)
        view = self._converge(latest) if latest is not None else None
        scope = self.scope_of(name)
        mode = self._current(scope)[name].enforcement_mode if scope else None
        return mode, view

    def engine_policies(self, names: tuple[str, ...]) -> dict[str, dict]:
        """The engine's own entries of ``names`` (ListPolicies); an AWS refusal passes through, so a view that cannot
        read the engine answers an error instead of "nothing blocking"."""
        try:
            return self._ready().listed(names)
        except ClientError as error:
            raise _aws_error(error) from None

    def _names(self, job) -> set[str]:
        command = self._state.worker_documents.get("command:" + job.job_ref)
        return {item["name"] for item in command.attributes["detail"]["policies"]} if command else set()

    def owners(self, readable: Callable[[str], bool]) -> GatewayPolicyOwners:
        """Every recorded policy name and its owning scope, for the scopes ``readable`` admits."""
        return GatewayPolicyOwners(owners={item.name: scope for scope, value in self._state.gateway_policy_sets.items()
                                           if readable(scope) for item in value.policies})

    def scopes_naming(self, client_ids: set[str]) -> list[str]:
        """The scopes with a permit naming any of ``client_ids`` (as a quoted principal ID or claim value)."""
        return sorted(scope for scope, value in self._state.gateway_policy_sets.items()
                      if any(item.statement.startswith("permit") and any(f'"{client}"' in item.statement
                                                                         for client in client_ids)
                             for item in value.policies))

    def emergency(self, scope_ref: str, policy: PolicyText, *, active: bool,
                  actor: str = "actor:unknown") -> GatewayPolicyOperation:
        """Publish one forbid in its final mode: ACTIVE at once for a pause (a forbid only removes access, so no
        shadow test; owner decision 2026-11-14), LOG_ONLY for its restore. Every other policy is kept as it is."""
        if not policy.statement.startswith("forbid"):
            raise HTTPException(422, "Only a forbid skips the shadow test.")
        with self._state.lock:
            head = self._state.control_bundle_heads.get(scope_ref)
            if head is None:
                raise HTTPException(409, "Enforce a Control profile for this scope before publishing policies.")
            updated = self._settled(scope_ref)
            updated[policy.name] = GatewayPolicy(
                **policy.model_dump(), enforcement_mode="ACTIVE" if active else "LOG_ONLY",
                shadow_tested_version=head.version if active else None)
            return self._submit(scope_ref, tuple(updated.values()), actor,
                                f"Executor {'pause' if active else 'restore'}: {policy.name}")

    def _ready(self) -> GatewayPolicyEngine:
        if self._engine is None or self._publisher is None:
            raise HTTPException(503, "No Gateway policy engine or bundle publisher is configured for this Console.")
        return self._engine

    def publish(self, request: PublishPolicies, actor: str = "actor:unknown") -> GatewayPolicyOperation:
        """Publish the policy set on the expected head; new or changed text starts LOG_ONLY."""
        with self._state.lock:
            self._head(request.scope_ref, request.expected_head_version)
            current = self._settled(request.scope_ref)
            names = {item.name for item in request.policies}
            if missing := sorted(set(current) - names):
                raise HTTPException(409, f"Publish keeps every policy; remove one through /v1/control/policies/remove: "
                                         f"{missing}")
            policies = []
            for item in request.policies:
                prior = current.get(item.name)
                unchanged = prior is not None and (prior.language, prior.statement) == (item.language, item.statement)
                # New or changed text always starts LOG_ONLY; unchanged text keeps its mode.
                try:
                    policies.append(prior if unchanged else GatewayPolicy(**item.model_dump()))
                except ValidationError as error:  # a per-policy native limit
                    raise HTTPException(422, str(error)) from error
            self._refuse_free_text(tuple(item for item in request.policies if item.name not in current
                                         or (current[item.name].language, current[item.name].statement)
                                         != (item.language, item.statement)))
            return self._submit(request.scope_ref, tuple(policies), actor, request.reason)

    def _refuse_free_text(self, changed: tuple[PolicyText, ...]) -> None:
        """S2: new or changed text must be what an AIGP generator renders; a spoke admin cannot widen hub access."""
        if not changed:
            return
        self._ready()
        if self._free_text is None:
            raise HTTPException(503, "No rendered-policy check is configured for this Console; nothing was published.")
        if names := self._free_text(changed):
            raise HTTPException(422, {"code": "policy_not_rendered", "message": "Only policies rendered by an AIGP "
                                      "generator from the approved configuration are accepted.", "policies": names})

    def activate(self, request: ActivatePolicies, actor: str = "actor:unknown") -> GatewayPolicyOperation:
        """Activate shadow-tested policies on the engine."""
        with self._state.lock:
            head = self._state.control_bundle_heads.get(request.scope_ref)
            if head is None:
                raise HTTPException(409, "Enforce a Control profile for this scope before activating policies.")
            current = self._settled(request.scope_ref)
            if len({item.name for item in request.policies}) != len(request.policies):
                raise HTTPException(422, "Name each policy once.")
            updated = dict(current)
            for item in request.policies:
                policy = current.get(item.name)
                if policy is None:
                    raise HTTPException(404, f"This scope has no policy named {item.name}.")
                if policy_digest(policy) != item.shadow_tested_digest:
                    # Race fix P3: ACTIVE only for the exact text whose LOG_ONLY decisions were reviewed.
                    raise HTTPException(409, f"The text of {item.name} changed since the shadow test; "
                                             "shadow-test its current text.")
                if policy.enforcement_mode != "ACTIVE":  # an ACTIVE one stays as it is: a retry is idempotent
                    updated[item.name] = GatewayPolicy(**{**policy.model_dump(), "enforcement_mode": "ACTIVE",
                                                          "shadow_tested_version": head.version})
            return self._submit(request.scope_ref, tuple(updated.values()), actor, request.reason)

    def remove(self, request: RemovePolicies, actor: str = "actor:unknown") -> GatewayPolicyOperation:
        """T10.11: the scope's set without ``names``; converging it DeletePolicy's them on the engine."""
        with self._state.lock:
            if self._state.control_bundle_heads.get(request.scope_ref) is None:
                raise HTTPException(409, "Enforce a Control profile for this scope before removing policies.")
            current = self._settled(request.scope_ref)
            if missing := sorted(set(request.names) - set(current)):
                raise HTTPException(404, f"This scope has no policy named {missing}.")
            if paused := sorted(name for name in request.names if is_pause_forbid(current[name])):
                raise HTTPException(409, f"An Executor pause is lifted by its restore, not removed: {paused}")
            return self._submit(request.scope_ref, tuple(item for name, item in current.items()
                                                         if name not in request.names), actor, request.reason)

    def set_mode(self, request: SetPolicyMode, actor: str = "actor:unknown") -> GatewayPolicyOperation:
        """T10.11: one policy LOG_ONLY or ACTIVE (UpdatePolicy enforcementMode); every other policy keeps its mode."""
        if request.enforcement_mode == "ACTIVE":
            if request.shadow_tested_digest is None:
                raise HTTPException(422, "ACTIVE needs the shadow-tested digest of the policy's current text.")
            return self.activate(ActivatePolicies(scope_ref=request.scope_ref, reason=request.reason, policies=(
                ShadowTestedPolicy(name=request.name, shadow_tested_digest=request.shadow_tested_digest),)), actor)
        with self._state.lock:
            if self._state.control_bundle_heads.get(request.scope_ref) is None:
                raise HTTPException(409, "Enforce a Control profile for this scope before changing policies.")
            current = self._settled(request.scope_ref)
            if (policy := current.get(request.name)) is None:
                raise HTTPException(404, f"This scope has no policy named {request.name}.")
            current[request.name] = GatewayPolicy(**{**policy.model_dump(), "enforcement_mode": "LOG_ONLY",
                                                     "shadow_tested_version": None})
            return self._submit(request.scope_ref, tuple(current.values()), actor, request.reason)

    def operation(self, scope_ref: str, operation_ref: str) -> GatewayPolicyOperation:
        """Read one write; a running one is re-applied (bounded wait) and commits once every policy is ACTIVE."""
        job = self._state.jobs.get(operation_ref)
        if job is None or job.kind != OPERATION_KIND or job.scope_ref != scope_ref:
            raise HTTPException(404, "This scope has no policy operation with that reference.")
        return self._converge(job)

    def _head(self, scope_ref, expected_version):
        head = self._state.control_bundle_heads.get(scope_ref)
        if head is None:
            raise HTTPException(409, "Enforce a Control profile for this scope before publishing policies.")
        if head.version != expected_version:
            raise HTTPException(409, "The bundle head moved. Reload and retry.")
        return head

    def _current(self, scope_ref) -> dict[str, GatewayPolicy]:
        current = self._state.gateway_policy_sets.get(scope_ref)
        return {item.name: item for item in current.policies} if current else {}

    def _settled(self, scope_ref) -> dict[str, GatewayPolicy]:
        """The committed set once no earlier write is still converging. A desired set built from the committed set
        before the pending write commits re-publishes what that write changed (np r5-c 11 Dec: a route disable,
        submitted while the ``*`` restore was still RUNNING, re-sent the ``*`` forbid ACTIVE until its expiry)."""
        # Converge a write nobody re-read (np 15 Nov: a RUNNING pause blocked every later pause with 409).
        if (pending := self._pending(scope_ref)) and self._converge(pending).state is JobState.RUNNING:
            raise HTTPException(409, {"message": "A policy operation for this scope is still converging; read it "
                                                 "until it finishes, then retry.",
                                      "operation_ref": pending.job_ref})
        return self._current(scope_ref)

    def _pending(self, scope_ref) -> ConsoleJob | None:
        return next((job for job in self._state.jobs.values() if job.kind == OPERATION_KIND
                     and job.scope_ref == scope_ref and job.state is JobState.RUNNING), None)

    def _check(self, scope_ref, policies) -> None:
        others = [item for key, value in self._state.gateway_policy_sets.items() if key != scope_ref
                  for item in value.policies]
        # One engine for every scope: a name belongs to one scope, so a spoke cannot redefine a hub rule.
        if taken := sorted({item.name for item in others} & {item.name for item in policies}):
            raise HTTPException(409, f"Another scope owns these policy names on the shared engine: {taken}")
        try:
            check_engine_limits((*others, *policies))
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        from aigp_console_api.enterprise import assert_control_change_available

        assert_control_change_available(self._state, scope_ref)

    def _submit(self, scope_ref, policies, actor, reason) -> GatewayPolicyOperation:
        """Record the desired set as a running operation (no engine call yet), then apply it once."""
        from uuid import uuid4

        from aigp_console_api.work import command_record, commit_records, initial_events

        self._ready()
        if self._pending(scope_ref):  # every caller builds ``policies`` from ``_settled``, under the same lock
            raise AssertionError("a policy write was built while an earlier one was still converging")
        self._check(scope_ref, policies)
        now = utc_now()
        job = ConsoleJob(job_ref=f"job:{uuid4()}", kind=OPERATION_KIND, state=JobState.RUNNING,
                         requested_by_ref=actor, scope_ref=scope_ref, journey_ref=f"journey:{uuid4()}",
                         created_at=now, updated_at=now)
        commit_records(self._state, (
            ("jobs", job.job_ref, job, None),
            ("job_events", job.job_ref, initial_events(job, "Gateway policy change submitted."), None),
            command_record(job, OPERATION_COMMAND, {
                "scope_ref": scope_ref, "reason": reason,
                "policies": [item.model_dump(mode="json") for item in policies]}),
        ))
        return self._converge(job, refuse=True)

    def _converge(self, job: ConsoleJob, *, refuse: bool = False) -> GatewayPolicyOperation:
        from agentic_harness.governance.policies.backends.agentcore.control_plane import (
            PolicyNotActiveError,
        )

        if job.state is not JobState.RUNNING:
            return self._operation_view(job)
        if utc_now() - job.created_at > OPERATION_DEADLINE:
            return self._finish(job, f"Not committed within {OPERATION_DEADLINE}. Re-publish to retry.")
        command = self._state.worker_documents.get("command:" + job.job_ref)
        policies = tuple(GatewayPolicy.model_validate(item) for item in command.attributes["detail"]["policies"])
        # A name in the committed set and not in the desired one is a removal (only RemovePolicies drops a name).
        before = self._current(job.scope_ref)
        removed = tuple(sorted(set(before) - {item.name for item in policies}))
        try:
            arns = self._ready().apply(policies, wait_seconds=_request_wait(), remove=removed)
        except PolicyNotActiveError as error:  # still validating or deleting: not a refusal, the next read converges
            statuses = {item.name: str(result.get("status") or "")
                        for item, result in zip(policies, error.results, strict=False)}
            statuses |= {item["name"]: str(item["status"]) for item in error.results[len(policies):]}
            return self._operation_view(job, statuses)
        except (ClientError, ValueError) as error:  # the AWS code or native CREATE_FAILED reasons, unchanged
            refusal = _aws_error(error)
            failed = self._finish(job, refusal.detail if isinstance(refusal.detail, str) else json.dumps(refusal.detail))
            if refuse:  # the submitting call answers with the refusal itself (the job records it as failed)
                raise refusal from error
            return failed
        with self._state.lock:
            try:
                self._check(job.scope_ref, policies)
            except HTTPException as error:
                return self._finish(job, str(error.detail))
            done = self._done(job, None)
            if policies == tuple(self._current(job.scope_ref).values()):  # nothing changed: nothing to commit
                return self._commit_job(job, done, ())
            from aigp_console_api.enterprise import governance_fence_record

            # Owner decision 11 Dec: a policy-only change publishes no bundle version, so spokes keep resolving on
            # the same hub (a pause moved hub:np@85 to @86 and quarantined every spoke's clients). The set binds to
            # the current head and the receipt carries its digest; the next real publish signs the set in.
            head = self._state.control_bundle_heads[job.scope_ref]
            current = self._state.gateway_policy_sets.get(job.scope_ref)
            policy_set = GatewayPolicySet(bundle_ref=head.bundle_ref, bundle_digest=head.bundle_digest,
                                          policies=policies)
            receipt = self._receipt(job, command.attributes["detail"].get("reason"), before, policy_set, removed,
                                    arns, head)
            # The fence CAS orders writers and the job CAS commits once; the set carries no version (document 0).
            return self._commit_job(job, done, (
                governance_fence_record(self._state, job.scope_ref),
                ("gateway_policy_sets", job.scope_ref, policy_set, 0 if current else None),
                ("evidence", receipt.evidence_ref, receipt, None)))

    def _receipt(self, job, reason, before, policy_set, removed, arns, head) -> EvidenceProjection:
        """T10.11: the evidence of one committed change: before and after set (name -> mode), the engine policy ARNs,
        the removed names, the engine mode, the approver and the reason. A policy change has no bundle version of its
        own, so the receipt names the head it applied on and the committed set's digest (its trace)."""
        now = utc_now()
        policies = policy_set.policies
        return EvidenceProjection(
            evidence_ref=f"gateway-policies:{job.scope_ref}:{job.job_ref}", journey_ref=job.journey_ref,
            category="gateway-policy-change", outcome="passed", producer="control:gateway-policies", observed_at=now,
            attributes={"scope_ref": job.scope_ref, "operation_ref": job.job_ref, "reason": reason,
                        "approver": job.requested_by_ref, "engine_mode": self._ready().mode,
                        "before": {name: item.enforcement_mode for name, item in before.items()},
                        "after": {item.name: item.enforcement_mode for item in policies},
                        "removed": list(removed), "policy_arns": arns,
                        "bundle_ref": head.bundle_ref, "head_version": head.version,
                        "policy_set_digest": content_digest(policy_set.model_dump(mode="json"))})

    def _done(self, job, failure):
        return job.model_copy(update={"state": JobState.FAILED if failure else JobState.SUCCEEDED,
                                      "version": job.version + 1, "progress": 100, "updated_at": utc_now(),
                                      "terminal_outcome": failure or "succeeded"})

    def _finish(self, job, failure) -> GatewayPolicyOperation:
        return self._commit_job(job, self._done(job, failure), ())

    def _commit_job(self, job, done, records) -> GatewayPolicyOperation:
        from aigp_console_api.work import commit_records, record_event

        try:
            commit_records(self._state, (*records, ("jobs", job.job_ref, done, job.version)))
        except HTTPException as error:
            if error.status_code != 409:
                raise
            return self._operation_view(self._state.jobs[job.job_ref])  # a concurrent read finished it first
        record_event(self._state, done, "Gateway policies committed." if done.state is JobState.SUCCEEDED
                     else f"Gateway policy change failed: {done.terminal_outcome}")
        return self._operation_view(done)

    def _operation_view(self, job, statuses=None) -> GatewayPolicyOperation:
        succeeded = job.state is JobState.SUCCEEDED
        if succeeded:
            command = self._state.worker_documents["command:" + job.job_ref]
            statuses = {item["name"]: "ACTIVE" for item in command.attributes["detail"]["policies"]}
        head = self._state.control_bundle_heads.get(job.scope_ref)
        return GatewayPolicyOperation(
            operation_ref=job.job_ref, scope_ref=job.scope_ref, state=job.state, statuses=statuses or {},
            head_version=head.version if succeeded and head else None,
            failure=job.terminal_outcome if job.state is JobState.FAILED else None)


def gateway_policy_router(authorize_scope, service: GatewayPolicyService) -> APIRouter:
    """Routes that read, publish and activate Gateway policies."""
    router = APIRouter(tags=["Gateway policies"])

    @router.get("/v1/control/policies", response_model=GatewayPolicyView)
    def read_policies(principal: Principal, scope_ref: str = Query(..., min_length=1, max_length=512)):
        authorize_scope(principal, "control:read", scope_ref)
        return service.view(scope_ref)

    @router.get("/v1/control/policies/owners", response_model=GatewayPolicyOwners)
    def read_policy_owners(principal: Principal):
        def readable(scope_ref: str) -> bool:
            try:
                authorize_scope(principal, "control:read", scope_ref)
            except HTTPException as error:
                if error.status_code != 403:
                    raise
                return False
            return True
        return service.owners(readable)

    @router.post("/v1/control/policies", response_model=GatewayPolicyOperation, status_code=202)
    def publish_policies(request: PublishPolicies, principal: Principal):
        authorize_scope(principal, "control:activate", request.scope_ref)
        return service.publish(request, principal.identity.subject_key)

    @router.post("/v1/control/policies/activate", response_model=GatewayPolicyOperation, status_code=202)
    def activate_policies(request: ActivatePolicies, principal: Principal):
        authorize_scope(principal, "control:activate", request.scope_ref)
        return service.activate(request, principal.identity.subject_key)

    @router.post("/v1/control/policies/remove", response_model=GatewayPolicyOperation, status_code=202)
    def remove_policies(request: RemovePolicies, principal: Principal):
        authorize_scope(principal, "control:activate", request.scope_ref)
        return service.remove(request, principal.identity.subject_key)

    @router.post("/v1/control/policies/mode", response_model=GatewayPolicyOperation, status_code=202)
    def set_policy_mode(request: SetPolicyMode, principal: Principal):
        authorize_scope(principal, "control:activate", request.scope_ref)
        return service.set_mode(request, principal.identity.subject_key)

    # Converging is the write the submitter was authorized for: the recorded set only, never new input.
    @router.get("/v1/control/policies/operations/{operation_ref}", response_model=GatewayPolicyOperation)
    def read_policy_operation(operation_ref: str, principal: Principal,
                              scope_ref: str = Query(..., min_length=1, max_length=512)):
        authorize_scope(principal, "control:read", scope_ref)
        return service.operation(scope_ref, operation_ref)

    return router


__all__ = [
    "ActivatePolicies",
    "AgentCorePolicyEngine",
    "GatewayPolicyEngine",
    "GatewayPolicyOperation",
    "GatewayPolicyOwners",
    "GatewayPolicyService",
    "GatewayPolicyView",
    "PolicyText",
    "PublishPolicies",
    "RemovePolicies",
    "SetPolicyMode",
    "ShadowTestedPolicy",
    "PauseForbids",
    "client_tool_permits",
    "gateway_fallbacks",
    "gateway_policy_router",
    "is_rendered",
    "pause_forbid_policy",
    "pause_forbids_from_environment",
    "policy_digest",
    "policy_engine_from_environment",
    "policy_service_from_environment",
    "rendered_check_from_environment",
    "runtime_guardrail_policies",
    "tool_rate_limit_policy",
]
