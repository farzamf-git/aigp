"""Bedrock Guardrails capability composition and local validation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

_AUTOMATED_REASONING_POLICY_VERSION_ARN = re.compile(
    r"^arn:aws(?:-[^:]+)?:bedrock:[a-z0-9-]{1,20}:[0-9]{12}:"
    r"automated-reasoning-policy/[a-z0-9]{12}:[1-9][0-9]{0,11}$"
)
_GUARDRAIL_PROFILE = re.compile(
    r"^(?:[a-z0-9-]+\.guardrail\.v[0-9]+:[0-9]+|"
    r"arn:aws(?:-[^:]+)?:bedrock:[a-z0-9-]{1,20}:[0-9]{12}:"
    r"guardrail-profile/[a-z0-9-]+\.guardrail\.v[0-9]+:[0-9]+)$"
)


class BedrockSafeguard(StrEnum):
    """Managed safeguards that may be composed into a Bedrock Guardrail."""

    CONTENT = "content"
    DENIED_TOPICS = "denied_topics"
    WORDS = "words"
    SENSITIVE_INFORMATION = "sensitive_information"
    PROMPT_ATTACK = "prompt_attack"
    CONTEXTUAL_GROUNDING = "contextual_grounding"
    AUTOMATED_REASONING = "automated_reasoning"


class EnforcementScope(StrEnum):
    """Where required guardrail use is enforced."""

    APPLICATION = "application"
    ACCOUNT = "account"
    ORGANIZATION = "organization"


class GuardrailTier(StrEnum):
    """Current Bedrock safeguard tiers."""

    CLASSIC = "CLASSIC"
    STANDARD = "STANDARD"


class GuardrailModality(StrEnum):
    """Current content-filter modalities."""

    TEXT = "TEXT"
    IMAGE = "IMAGE"


class GuardrailFilterAction(StrEnum):
    """Current input/output actions for content-filter detections."""

    BLOCK = "BLOCK"
    NONE = "NONE"


@dataclass(frozen=True)
class BedrockGuardrailPlan:
    """A locally validated managed-guardrail deployment/binding plan.

    This is guardrail-specific composition, not a generic API contract. It
    prevents combinations that AWS rejects or that silently weaken production
    controls before a deployment adapter creates resources.
    """

    guardrail_id: str | None
    version: str | None
    safeguards: frozenset[BedrockSafeguard]
    enforcement_scope: EnforcementScope = EnforcementScope.APPLICATION
    production: bool = True
    trace_enabled: bool = False
    cross_region_profile: str | None = None
    automated_reasoning_policy_arns: tuple[str, ...] = ()
    selective_content: bool = False
    content_filter_tier: GuardrailTier = GuardrailTier.CLASSIC
    denied_topics_tier: GuardrailTier = GuardrailTier.CLASSIC
    input_modalities: tuple[GuardrailModality, ...] = (GuardrailModality.TEXT,)
    output_modalities: tuple[GuardrailModality, ...] = (GuardrailModality.TEXT,)
    input_action: GuardrailFilterAction = GuardrailFilterAction.BLOCK
    output_action: GuardrailFilterAction = GuardrailFilterAction.BLOCK
    input_enabled: bool = True
    output_enabled: bool = True

    def validate(self) -> None:
        """Raise ``ValueError`` for unsupported or unsafe combinations."""

        if not self.guardrail_id:
            raise ValueError("enabled managed guardrail requires guardrail_id")
        if not self.version:
            raise ValueError("enabled managed guardrail requires guardrail_version")
        if self.production and self.version == "DRAFT":
            raise ValueError("production guardrails must pin an immutable numbered version")
        if self.production and self.trace_enabled:
            raise ValueError("production guardrail trace must be disabled")
        if not self.input_modalities or not self.output_modalities:
            raise ValueError("content-filter modalities must not be empty")
        if (
            GuardrailTier.STANDARD in {self.content_filter_tier, self.denied_topics_tier}
            and not self.cross_region_profile
        ):
            raise ValueError("STANDARD Bedrock Guardrail tiers require a cross-region profile")
        if self.cross_region_profile and not _GUARDRAIL_PROFILE.fullmatch(
            self.cross_region_profile
        ):
            raise ValueError("invalid guardrail cross-region profile identifier")
        if BedrockSafeguard.CONTEXTUAL_GROUNDING in self.safeguards and not self.selective_content:
            raise ValueError(
                "contextual grounding requires selective guardContent query/source qualification"
            )
        if BedrockSafeguard.AUTOMATED_REASONING in self.safeguards:
            if self.enforcement_scope is not EnforcementScope.APPLICATION:
                raise ValueError(
                    "automated reasoning is unsupported by account/organization enforcement"
                )
            if not self.cross_region_profile:
                raise ValueError("automated reasoning requires a guardrail cross-region profile")
            if not self.automated_reasoning_policy_arns:
                raise ValueError("automated reasoning requires at least one policy version ARN")
            if len(self.automated_reasoning_policy_arns) > 2:
                raise ValueError("automated reasoning supports at most two policy version ARNs")
            invalid_arns = [
                arn
                for arn in self.automated_reasoning_policy_arns
                if not _AUTOMATED_REASONING_POLICY_VERSION_ARN.fullmatch(arn)
            ]
            if invalid_arns:
                raise ValueError("automated reasoning requires immutable policy version ARNs")


__all__ = [
    "BedrockGuardrailPlan",
    "BedrockSafeguard",
    "EnforcementScope",
    "GuardrailFilterAction",
    "GuardrailModality",
    "GuardrailTier",
]
