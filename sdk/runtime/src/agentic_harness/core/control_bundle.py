"""``ControlBundle`` v1: the frozen schema of every control area Control publishes.

Schema only. Control fills it, Build and Execution read it; nothing here
resolves, signs or enforces a bundle. Every field has a safe default, so a
stored v1 record that predates an optional field still loads, and unknown
fields are refused (``extra="forbid"``). Rule models added without a docstring keep a
comment instead: a docstring becomes a JSON Schema description and moves the frozen v1 digest.
"""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import Field, model_validator

from agentic_harness.core.control_profiles import ControlMode
from agentic_harness.execution.memory.providers.agentcore.resources import NamespaceKeySpec
from agentic_harness.shared.config.canonical import content_digest
from agentic_harness.shared.contracts import ImmutableSchema
from agentic_harness.shared.identity.authorization.requirements import TargetIdentityRequirements

CONTROL_BUNDLE_SCHEMA = "aigp.control-bundle.v1"
_REF = Field(min_length=1, max_length=512)
_ARN = r"^arn:aws[a-z-]*:[a-z0-9-]+:[a-z0-9-]*:[0-9]{0,12}:.+$"


def _unique(name: str, values: tuple[object, ...]) -> None:
    if len(values) != len(set(values)):
        raise ValueError(f"{name} entries must be unique")


# The call-context fields a bundle can require on every call.
class CallContextField(StrEnum):
    SESSION_REF = "session_ref"
    WORKLOAD_REF = "workload_ref"
    PRINCIPAL_REF = "principal_ref"


class CallContext(ImmutableSchema):
    """Per-call context; ``session_ref`` comes only from the Runtime session ID."""

    session_ref: str = Field(pattern=r"^runtime-session:\S{33,256}$")
    workload_ref: str = _REF
    principal_ref: str | None = Field(default=None, min_length=1, max_length=512)
    on_behalf_of: bool = False

    @classmethod
    def from_runtime_session(
        cls,
        runtime_session_id: str,
        *,
        workload_ref: str,
        principal_ref: str | None = None,
        on_behalf_of: bool = False,
    ) -> CallContext:
        """Bind the session from the AgentCore Runtime session ID, never a free header."""

        return cls(
            session_ref=f"runtime-session:{runtime_session_id}",
            workload_ref=workload_ref,
            principal_ref=principal_ref,
            on_behalf_of=on_behalf_of,
        )


# Approved identity providers, workload identity rules and the call context each call must carry.
class IdentityRules(ImmutableSchema):
    approved_idp_refs: tuple[str, ...] = ()
    workload_identity_rules: tuple[TargetIdentityRequirements, ...] = ()
    on_behalf_of_allowed: bool = False
    required_call_context: tuple[CallContextField, ...] = (
        CallContextField.SESSION_REF,
        CallContextField.WORKLOAD_REF,
    )

    @model_validator(mode="after")
    def _check(self) -> IdentityRules:
        _unique("approved_idp_refs", self.approved_idp_refs)
        _unique("required_call_context", self.required_call_context)
        return self


# Where telemetry and audit go: log groups, X-Ray tracing, CloudTrail trails and archives.
class SinkRules(ImmutableSchema):
    log_group_arns: tuple[str, ...] = ()
    xray_tracing_required: bool = True
    cloudtrail_trail_arns: tuple[str, ...] = ()
    archive_refs: tuple[str, ...] = ()


# KMS keys (by key ARN), encryption requirements and retention for stored data.
class KeysStorageRules(ImmutableSchema):
    kms_key_arns: tuple[str, ...] = ()
    key_policy_pattern_ref: str | None = Field(default=None, min_length=1, max_length=512)
    customer_managed_keys_required: bool = True
    encryption_required_resource_types: tuple[str, ...] = ()
    retention_days: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _check(self) -> KeysStorageRules:
        if any(not arn.startswith("arn:") or ":alias/" in arn for arn in self.kms_key_arns):
            raise ValueError("KMS keys are referenced by key ARN, never by alias")
        return self


# A Bedrock guardrail pinned to a numbered version.
class GuardrailRef(ImmutableSchema):
    guardrail_identifier: str = _REF
    version: str = Field(pattern=r"^[1-9][0-9]{0,7}$")  # a numbered version; DRAFT is refused


# A Gateway interceptor Lambda pinned to a published version and its code hash.
class InterceptorRef(ImmutableSchema):
    function_arn: str = Field(
        pattern=r"^arn:aws[a-z-]*:lambda:[a-z0-9-]+:[0-9]{12}:function:[A-Za-z0-9_-]+:[0-9]+$"
    )
    code_sha256: str = Field(min_length=44, max_length=64)


# The scope level a budget rule applies to.
class BudgetLevel(StrEnum):
    ACCOUNT = "account"
    LOB = "lob"
    USE_CASE = "use_case"
    AGENT = "agent"
    SESSION = "session"


# What happens when spend reaches a budget limit.
class BreachAction(StrEnum):
    WARN = "warn"
    THROTTLE = "throttle"
    REFUSE = "refuse"


def _unset(default: object) -> dict:
    # CTL-8 fields were added to v1: left at their default they are not serialized, so stored
    # bundles and kit pins keep their digests.
    return {"default": default, "exclude_if": lambda value: value == default}


# A spend limit in USD for one scope at one level, and the action on breach.
class BudgetRule(ImmutableSchema):
    level: BudgetLevel
    scope_ref: str = _REF
    limit_usd: Decimal = Field(gt=0, max_digits=18, decimal_places=6)
    breach_action: BreachAction = BreachAction.REFUSE
    # The native Gateway rate-limit counts a throttle rule writes (CTL-7); never derived from a price.
    requests_per_minute: int | None = Field(ge=1, le=10_000_000, **_unset(None))
    tokens_per_minute: int | None = Field(ge=1, le=10_000_000, **_unset(None))  # inference targets only

    @model_validator(mode="after")
    def _counts_throttle_only(self) -> BudgetRule:
        if self.requests_per_minute is None and self.tokens_per_minute is None:
            return self
        if self.breach_action is not BreachAction.THROTTLE:
            raise ValueError("rate-limit counts belong to a throttle rule")
        if self.level is BudgetLevel.SESSION:
            raise ValueError("a Gateway rate limit has no per-session dimension")
        return self


_USD = {"gt": 0, "max_digits": 18, "decimal_places": 6}


class GatewayBudgetLimit(ImmutableSchema):
    """One per-window cap the Gateway interceptors hold every call against, named by a hub budget level."""

    level: Literal[BudgetLevel.USE_CASE, BudgetLevel.AGENT]
    window: Literal["day", "month"]
    amount_usd: Decimal = Field(**_USD)


class GatewayBudget(ImmutableSchema):
    """The Gateway budget caps. Control owns them (owner decision 2026-11-11); the Gateway
    interceptors read them from the enforced hub bundle and admit no call without them."""

    single_request_limit_usd: Decimal = Field(**_USD)
    limits: tuple[GatewayBudgetLimit, ...] = Field(min_length=2, max_length=4)

    @model_validator(mode="after")
    def _check(self) -> GatewayBudget:
        _unique("gateway budget limits", tuple((item.level, item.window) for item in self.limits))
        if {item.level for item in self.limits} != {BudgetLevel.USE_CASE, BudgetLevel.AGENT}:
            raise ValueError("the Gateway budget caps both the use case and the agent")
        return self


class ModelRequestLimits(ImmutableSchema):
    """The model request an agent may send on a Gateway model route. Control owns these maxima next to the budgets
    (owner decision 2026-11-11): the approved configuration derives each model route's request schema and price
    ceiling from them, the interceptor enforces that schema, and the agent reads them so it never sends more."""

    system_chars: int = Field(ge=1, le=100_000)
    history_turns: int = Field(ge=0, le=20)
    history_turn_chars: int = Field(ge=1, le=100_000)  # one earlier question or answer
    documents: int = Field(ge=1, le=10)
    document_chars: int = Field(ge=1, le=100_000)
    request_turn_chars: int = Field(ge=1, le=100_000)  # the new user turn: the documents, their tags, the question
    max_tokens: int = Field(ge=1, le=100_000)
    temperature_max: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _check(self) -> ModelRequestLimits:
        if self.request_turn_chars < self.documents * self.document_chars:
            raise ValueError("the request turn must hold every document")
        if self.request_turn_chars <= self.history_turn_chars:
            raise ValueError("the request turn is the one long turn; history turns are shorter")
        return self

    @property
    def input_chars(self) -> int:
        """The most characters one request carries: the system prompt, every history turn and the request turn."""
        return self.system_chars + self.history_turns * self.history_turn_chars + self.request_turn_chars


def _closed(properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def _text_block(min_length: int, max_length: int) -> dict:
    return {"type": "array", "minItems": 1, "maxItems": 1, "items": _closed({
        "type": {"type": "string", "maxLength": 16, "const": "text"},
        "text": {"type": "string", "minLength": min_length, "maxLength": max_length}})}


def model_request_schema(limits: ModelRequestLimits) -> dict:
    """The closed InvokeModel body the agent sends (SDK converse: system, messages, max_tokens), bounded
    by Control's model_request maxima. The one builder: the Gateway interceptor's check against the signed head
    calls it, and model_request_shape (the approved configuration's argument_schema) calls it at the ceilings. Every history turn is at most
    history_turn_chars; contains/maxContains lets exactly one turn, the request turn, be longer (up to
    request_turn_chars)."""
    def message(min_length: int) -> dict:
        return _closed({"role": {"type": "string", "maxLength": 16, "enum": ["user", "assistant"]},
                        "content": _text_block(min_length, limits.request_turn_chars)})
    return _closed({
        "anthropic_version": {"type": "string", "maxLength": 64, "const": "bedrock-2023-05-31"},
        "system": _text_block(1, limits.system_chars),
        "max_tokens": {"type": "integer", "minimum": 1, "maximum": limits.max_tokens},
        # No temperature: the current Claude models on Bedrock refuse it (np 2026-11-13, onboarding-agent #29);
        # Control's temperature_max still bounds the agent's own setting.
        "messages": {"type": "array", "minItems": 1, "maxItems": limits.history_turns + 1, "items": message(1),
                     "contains": message(limits.history_turn_chars + 1), "minContains": 0, "maxContains": 1}})


def model_request_shape() -> dict:
    """The closed InvokeModel body with no Control limits: model_request_schema at ModelRequestLimits' field
    ceilings. The approved configuration's model-route argument_schema; the signed head's model_request is the one
    owner of the limits, and the Gateway interceptor checks every model body against model_request_schema of it."""
    def ceiling(name: str) -> int:
        return next(item.le for item in ModelRequestLimits.model_fields[name].metadata if hasattr(item, "le"))
    request = ceiling("request_turn_chars")
    return model_request_schema(ModelRequestLimits.model_construct(
        system_chars=ceiling("system_chars"), history_turns=ceiling("history_turns"),
        history_turn_chars=min(ceiling("history_turn_chars"), request - 1),  # the validator's one-long-turn rule
        request_turn_chars=request, max_tokens=ceiling("max_tokens")))


class MemoryStrategyType(StrEnum):
    """The AgentCore Memory strategy types, as ``GetMemory`` names them."""

    SEMANTIC = "SEMANTIC"
    SUMMARIZATION = "SUMMARIZATION"
    USER_PREFERENCE = "USER_PREFERENCE"
    EPISODIC = "EPISODIC"
    CUSTOM = "CUSTOM"


class MemoryStrategyRule(ImmutableSchema):
    """One long-term strategy the Controller sets; a kit keeps it and may only add others."""

    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,47}$")
    type: MemoryStrategyType
    # AgentCore: 31 days or more, or none
    record_expiry_days: int | None = Field(default=None, ge=31)


class MemoryRules(ImmutableSchema):
    """Hub memory rules (CTL-8). Expiry values are upper bounds: a kit may keep data shorter, never longer.

    Event expiry is fixed when AgentCore writes the event, so a rule change applies to new events only.
    """

    namespace_keys: tuple[NamespaceKeySpec, ...] = ()
    event_expiry_days: int = Field(default=7, ge=7, le=365)
    encryption_key_arn: str | None = Field(default=None, pattern=_ARN)
    # each kit memory-access statement conditions on these
    iam_condition_keys: tuple[str, ...] = Field(**_unset(()))
    record_expiry_days: int | None = Field(ge=31, **_unset(None))  # None: no hub limit on records
    max_strategies: int = Field(ge=1, le=6, **_unset(6))
    strategies: tuple[MemoryStrategyRule, ...] = Field(**_unset(()))

    @model_validator(mode="after")
    def _check(self) -> MemoryRules:
        if self.encryption_key_arn is not None and ":alias/" in self.encryption_key_arn:
            raise ValueError("the memory key is referenced by key ARN, never by alias")
        _unique("namespace_keys", tuple(item.key for item in self.namespace_keys))
        _unique("iam_condition_keys", self.iam_condition_keys)
        _unique("strategies", tuple(item.name for item in self.strategies))
        if len(self.strategies) > self.max_strategies:
            raise ValueError(f"at most {self.max_strategies} memory strategies")
        if any(":" not in key for key in self.iam_condition_keys):
            raise ValueError("IAM condition keys use the service:key form")
        limit = self.record_expiry_days
        if limit is not None and any(
            item.record_expiry_days is None or item.record_expiry_days > limit
            for item in self.strategies
        ):
            raise ValueError(f"every strategy's records expire within the hub's {limit} days")
        return self


# Timeout, retry and circuit-breaker limits for calls.
class ResilienceRules(ImmutableSchema):
    timeout_ms: int = Field(default=30_000, ge=1, le=900_000)
    max_retries: int = Field(default=2, ge=0, le=10)
    circuit_failure_threshold: int = Field(default=5, ge=1)
    circuit_open_ms: int = Field(default=30_000, ge=1)


class EditionSwitches(ImmutableSchema):
    """The demo or production edition of one environment, signed with its bundle (owner decision 2026-11-11).

    production/hardening.toml only seeds it at hub publish; stack steps, the kit generator and the hook-up flow read
    these values from the verified bundle head. ``parameters``: CloudFormation parameter name -> value
    (DataDeletionPolicy, LogRetentionDays, OnboardingWindowHours, IamAnalysis, ...).
    """

    mode: Literal["demo", "production"]
    key_mode: Literal["per_use_case", "per_purpose"]
    parameters: dict[str, str] = Field(min_length=1)


class ControlBundle(ImmutableSchema):
    """One versioned, digest-addressed set of control rules for a scope."""

    schema_version: Literal["aigp.control-bundle.v1"] = CONTROL_BUNDLE_SCHEMA
    bundle_id: str = Field(min_length=1, max_length=256)
    version: int = Field(ge=1)
    base_version: int | None = Field(default=None, ge=1)  # head this was built on (T3 CAS)
    scope_ref: str = _REF
    hub_ref: str | None = Field(default=None, min_length=1, max_length=512)
    mode: ControlMode = ControlMode.ENFORCE
    stages: tuple[str, ...] = ()
    catalog_arns: tuple[str, ...] = ()
    evaluation_refs: tuple[str, ...] = ()
    security_standard_refs: tuple[str, ...] = ()
    best_practice_refs: tuple[str, ...] = ()
    denied_iam_actions: tuple[str, ...] = ()
    identity: IdentityRules = IdentityRules()
    sinks: SinkRules = SinkRules()
    keys_storage: KeysStorageRules = KeysStorageRules()
    guardrails: tuple[GuardrailRef, ...] = ()
    interceptors: tuple[InterceptorRef, ...] = ()
    budgets: tuple[BudgetRule, ...] = ()
    gateway_budget: GatewayBudget | None = Field(**_unset(None))
    model_request: ModelRequestLimits | None = Field(**_unset(None))
    memory_rules: MemoryRules = MemoryRules()
    resilience: ResilienceRules = ResilienceRules()
    edition: EditionSwitches | None = Field(**_unset(None))

    @model_validator(mode="after")
    def _check(self) -> ControlBundle:
        if self.base_version is not None and self.base_version >= self.version:
            raise ValueError("base_version must precede version")
        if self.hub_ref == self.ref:
            raise ValueError("a bundle cannot name itself as its hub")
        for name in ("stages", "catalog_arns", "evaluation_refs", "denied_iam_actions"):
            _unique(name, getattr(self, name))
        _unique("budgets", tuple((rule.level, rule.scope_ref) for rule in self.budgets))
        _unique("interceptors", tuple(item.function_arn for item in self.interceptors))
        if any(not stage or not stage.isidentifier() for stage in self.stages):
            raise ValueError("stage names must be simple identifiers")
        if any(
            ":" not in action or " " in action or action.startswith(":")
            for action in self.denied_iam_actions
        ):
            raise ValueError("denied IAM actions use the service:Action form")
        return self

    @property
    def ref(self) -> str:
        """``<bundle_id>@<version>``, the reference a hub or pin names."""
        return f"{self.bundle_id}@{self.version}"

    @property
    def digest(self) -> str:
        """Content digest of the canonical bundle."""
        return content_digest(self)


__all__ = [
    "CONTROL_BUNDLE_SCHEMA",
    "BreachAction",
    "BudgetLevel",
    "BudgetRule",
    "CallContext",
    "CallContextField",
    "ControlBundle",
    "EditionSwitches",
    "GatewayBudget",
    "GatewayBudgetLimit",
    "GuardrailRef",
    "IdentityRules",
    "InterceptorRef",
    "KeysStorageRules",
    "MemoryRules",
    "MemoryStrategyRule",
    "MemoryStrategyType",
    "ModelRequestLimits",
    "ResilienceRules",
    "SinkRules",
    "model_request_schema",
    "model_request_shape",
]
