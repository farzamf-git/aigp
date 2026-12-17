"""AppConfig reader for Gateway overrides and the per-client version head.

Native first: Control writes both documents as AppConfig hosted
configurations (separate environments, zero-bake strategy). This reader polls
``appconfigdata`` ``GetLatestConfiguration`` and records the instant of its last
successful poll, because the AppConfig Lambda extension does not expose poll
age. A document older than the staleness bound, or one that fails validation,
denies every call (fail closed). Deadlines are ``expires_at`` fields; the store
has no physical TTL (F7.1).
"""

from __future__ import annotations

import json
import logging
import os
from datetime import timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from agentic_harness.control_plane.routing.resilience.fleet import TargetAvailabilityOverride
from agentic_harness.core.bundle_guardrails import GuardrailSettings
from agentic_harness.core.clock import Clock, SystemClock
from agentic_harness.core.control_bundle import (
    BudgetRule,
    GatewayBudget,
    GuardrailRef,
    ModelRequestLimits,
)
from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.providers.aws.custom_interceptors import ChainEntry
from aigp_console_api.providers.aws.shared_gateway_configuration import Ref

POLL_SECONDS = 45  # owner 2026-11-12
# Two missed polls plus margin before the interceptors refuse (fail closed).
STALENESS_BOUND_SECONDS = 2 * POLL_SECONDS + 30
Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
# The approved configuration object's coordinates, defined once for the pin profile and the Gateway head (DR24 A5).
PinKey = Annotated[str, Field(pattern=r"^approved-platform/onboarding/[a-f0-9]{64}\.json$")]
PinVersion = Annotated[str, Field(min_length=1, max_length=1024)]
PinSha256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


# AppConfig Data refuses RequiredMinimumPollIntervalInSeconds below 15 (live 2026-11-12: every interceptor session
# start failed at 10, so the head was always stale).
MIN_POLL_SECONDS = 15
LOGGER = logging.getLogger(__name__)


class OverridesStale(RuntimeError):
    """No valid document was polled within the staleness bound."""


class ClientControl(ImmutableSchema):
    binding: Literal["verified", "quarantined"]
    # Head N first, then N-1 during the pointer lag; anything older is refused.
    versions: tuple[Digest, ...] = Field(min_length=1, max_length=2)
    # Resolved hub or spoke Guardrails (X-0 field); empty means the flag is off.
    guardrails: tuple[GuardrailRef, ...] = Field(default=(), max_length=2)
    # CTL-9: Guardrails are on for this client; with none defined, model routes are refused.
    guardrails_required: bool = False
    # Resolved custom interceptor chain (EXE-5): hub entries, then spoke entries.
    interceptors: tuple[ChainEntry, ...] = Field(default=(), max_length=16)
    # Resolved budget rules (CTL-7): at most one per level, held in one ledger transaction.
    budgets: tuple[BudgetRule, ...] = Field(default=(), max_length=5)
    # The enforced hub bundle's Gateway caps; with none, every call is refused (Control owns budgets).
    gateway_budget: GatewayBudget | None = None
    # The enforced hub bundle's model request limits (T10.3); with none, every model route is refused.
    model_request: ModelRequestLimits | None = None

    @model_validator(mode="after")
    def _distinct(self):
        if len(set(self.versions)) != len(self.versions):
            raise ValueError("Client versions must be distinct")
        if len({rule.level for rule in self.budgets}) != len(self.budgets):
            raise ValueError("A client has at most one budget rule per level")
        if len({(item.function_arn, item.phase) for item in self.interceptors}) != len(self.interceptors):
            raise ValueError("A custom interceptor runs at most once per phase")
        return self


class EnforcedBundle(ImmutableSchema):
    """The enforced hub bundle and its paired catalog; both fold into every client version (T1)."""

    bundle_digest: Digest
    catalog_digest: Digest | None = None


class HeadPin(ImmutableSchema):
    """DR24 A5: the approved configuration pin the outbox computed this head's versions from (a copy; the bucket is
    the Console manifest bucket). ``host.py approved-configuration`` stays the pin's only writer."""

    key: PinKey
    version: PinVersion
    sha256: PinSha256


HEAD_V1, HEAD_V2 = "aigp.gateway-head.v1", "aigp.gateway-head.v2"


class GatewayHead(ImmutableSchema):
    # v2 carries the pin, v1 never does. shortcut: v1 is accepted for one roll, then dropped (runbook
    # np-live-batch-1.md, "Approved configuration pin in the Gateway head").
    schema_version: Literal["aigp.gateway-head.v1", "aigp.gateway-head.v2"] = HEAD_V1
    approved_configuration: HeadPin | None = None
    # The bundle head N was computed with; the interceptor folds the same value into its version.
    enforced: EnforcedBundle
    # Keyed by binding (SharedGatewayConfiguration.binding_key, T8.3): a client ID, or a scope_ref for a shared client.
    clients: dict[Ref, ClientControl] = Field(max_length=64)
    # CTL-9: the last Guardrail settings the outbox saw per hub or spoke scope, so a hub
    # head and a spoke head each re-resolve every client without reading the other.
    guardrail_scopes: dict[str, GuardrailSettings] = Field(default_factory=dict, max_length=256)
    # The enforced hub head's budget rules and Gateway caps, so a spoke head re-resolves every client too.
    budget_rules: tuple[BudgetRule, ...] = Field(default=(), max_length=256)
    gateway_budget: GatewayBudget | None = None
    model_request: ModelRequestLimits | None = None

    @model_validator(mode="after")
    def _pinned_only_in_v2(self):
        if (self.schema_version == HEAD_V2) != (self.approved_configuration is not None):
            raise ValueError("A v2 Gateway head carries the approved configuration pin; a v1 head never does")
        return self


OVERRIDES_V1, OVERRIDES_V2 = "aigp.gateway-overrides.v1", "aigp.gateway-overrides.v2"


class GatewayOverrides(ImmutableSchema):
    # v2 records may carry a budget cap (``budget_limit_usd``); v1 never does. The Console writes v2 only when its
    # parameter GatewayOverridesSchema is v2, set once every interceptor reads both (runbook np-live-batch-1.md,
    # "Budget caps in the Gateway overrides"). v1 stays readable: the foundation's first document is v1.
    schema_version: Literal["aigp.gateway-overrides.v1", "aigp.gateway-overrides.v2"] = OVERRIDES_V1
    overrides: tuple[TargetAvailabilityOverride, ...] = Field(default=(), max_length=256)

    @model_validator(mode="after")
    def _caps_only_in_v2(self):
        if self.schema_version == OVERRIDES_V1 and any(item.budget_limit_usd is not None for item in self.overrides):
            raise ValueError("A v1 overrides document carries no budget cap")
        return self


class ApprovedConfigurationPin(ImmutableSchema):
    """DR24 A1: the approved onboarding configuration the interceptors and the outbox enforce, read at run time.

    ``host.py approved-configuration`` is its only writer (one hosted version in the Gateway control application);
    the reader re-checks the object's version, size and SHA-256 (platform_onboarding.configured_reference).
    """

    schema_version: Literal["aigp.approved-configuration-pin.v1"] = "aigp.approved-configuration-pin.v1"
    bucket: str = Field(pattern=r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
    key: PinKey
    version: PinVersion
    sha256: PinSha256


class AppConfigDocumentReader[Document: BaseModel]:
    """In-process cache of one AppConfig profile with a fail-closed age bound."""

    def __init__(self, client, model: type[Document], *, application: str, environment: str,
                 profile: str, poll_interval_seconds: int = POLL_SECONDS, clock: Clock | None = None,
                 staleness_bound_seconds: int = STALENESS_BOUND_SECONDS):
        if type(poll_interval_seconds) is not int or not MIN_POLL_SECONDS <= poll_interval_seconds <= POLL_SECONDS:
            raise ValueError(f"AppConfig poll interval must be {MIN_POLL_SECONDS} to {POLL_SECONDS} seconds")
        self.client, self.model = client, model
        self.session = dict(ApplicationIdentifier=application, EnvironmentIdentifier=environment,
                            ConfigurationProfileIdentifier=profile,
                            RequiredMinimumPollIntervalInSeconds=poll_interval_seconds)
        self.interval = timedelta(seconds=poll_interval_seconds)
        self.bound = timedelta(seconds=staleness_bound_seconds)
        self.clock = clock or SystemClock()
        self.token = None
        self.document: Document | None = None
        self.invalid = False
        self.last_success = None
        self.next_poll = None

    def _poll(self):
        if self.token is None:
            self.token = self.client.start_configuration_session(**self.session)["InitialConfigurationToken"]
        result = self.client.get_latest_configuration(ConfigurationToken=self.token)
        self.token = result["NextPollConfigurationToken"]
        raw = result["Configuration"].read()
        if raw:  # empty means unchanged since the last poll
            try:
                self.document, self.invalid = self.model.model_validate(json.loads(raw)), False
            except ValueError:
                # Every call now refuses with 503 control_state_stale: say why (writer and reader schema drift).
                LOGGER.error("AppConfig document for %s failed validation",
                             self.session["ConfigurationProfileIdentifier"], exc_info=True)
                self.document, self.invalid = None, True
        self.last_success = self.clock.now()

    def poll_age_seconds(self) -> float | None:
        return None if self.last_success is None else (self.clock.now() - self.last_success).total_seconds()

    def current(self) -> Document:
        now = self.clock.now()
        if self.next_poll is None or now >= self.next_poll:
            self.next_poll = now + self.interval
            try:
                self._poll()
            except Exception:
                LOGGER.warning("AppConfig poll failed for %s", self.session["ConfigurationProfileIdentifier"],
                               exc_info=True)
                self.token = None  # keep the cache; the age bound decides
        if self.invalid:
            raise OverridesStale("The deployed AppConfig document failed validation")
        if self.document is None or self.last_success is None or now - self.last_success > self.bound:
            raise OverridesStale("AppConfig document is older than the staleness bound")
        return self.document


def configured_readers(client, *, clock: Clock | None = None):
    """Build the head and overrides readers from the declared Lambda environment."""
    env = os.environ
    application = env["AIGP_GATEWAY_APPCONFIG_APPLICATION"]
    interval = int(env.get("AIGP_GATEWAY_APPCONFIG_POLL_SECONDS", str(POLL_SECONDS)))
    head = AppConfigDocumentReader(
        client, GatewayHead, application=application, environment=env["AIGP_GATEWAY_HEAD_ENVIRONMENT"],
        profile=env["AIGP_GATEWAY_HEAD_PROFILE"], poll_interval_seconds=interval, clock=clock)
    overrides = AppConfigDocumentReader(
        client, GatewayOverrides, application=application,
        environment=env["AIGP_GATEWAY_OVERRIDES_ENVIRONMENT"], profile=env["AIGP_GATEWAY_OVERRIDES_PROFILE"],
        poll_interval_seconds=interval, clock=clock)
    return head, overrides

