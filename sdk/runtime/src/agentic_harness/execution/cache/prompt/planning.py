"""Provider-neutral prompt-cache capabilities and planning."""

from __future__ import annotations

from enum import StrEnum
from fnmatch import fnmatchcase

from pydantic import Field, model_validator

from agentic_harness.execution.cache.contracts.models import ImmutableModel
from agentic_harness.execution.cache.keying.factory import stable_content_digest


class PromptCacheProvider(StrEnum):
    """Bedrock inference APIs with prompt-cache controls."""

    BEDROCK_CONVERSE = "bedrock-converse"
    BEDROCK_ANTHROPIC_MESSAGES = "bedrock-anthropic-messages"
    BEDROCK_RESPONSES = "bedrock-responses"


class PromptCacheTTL(StrEnum):
    """Current Bedrock prompt-cache TTL choices."""

    FIVE_MINUTES = "5m"
    THIRTY_MINUTES = "30m"
    ONE_HOUR = "1h"


class PromptSegmentKind(StrEnum):
    SYSTEM = "system"
    TOOL_DEFINITIONS = "tool-definitions"
    EXAMPLES = "examples"
    REFERENCE = "reference"
    DYNAMIC_CONTEXT = "dynamic-context"
    USER = "user"


class PromptCacheCapability(ImmutableModel):
    """Capability for one provider/model pattern."""

    provider: PromptCacheProvider
    model_pattern: str = Field(min_length=1)
    minimum_tokens: int = Field(ge=1)
    supported_ttls: frozenset[PromptCacheTTL]
    max_cache_points: int = Field(default=4, ge=1)
    simplified_cache_points: bool = False


class PromptSegment(ImmutableModel):
    """Content-free description of one ordered prompt segment."""

    kind: PromptSegmentKind
    token_count: int = Field(ge=0)
    content_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    stable: bool


class PromptCachePlan(ImmutableModel):
    """Decision for one stable prompt prefix."""

    eligible: bool
    reason: str = Field(min_length=1, max_length=96, pattern=r"^[a-z0-9-]+$")
    provider: PromptCacheProvider
    model_id: str
    requested_ttl: PromptCacheTTL
    minimum_tokens: int | None = None
    prefix_tokens: int = Field(default=0, ge=0)
    cache_point_after: int | None = Field(default=None, ge=0)
    prefix_digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    simplified_cache_points: bool = False

    @model_validator(mode="after")
    def _eligible_plan_is_complete(self) -> PromptCachePlan:
        if self.eligible and (
            self.minimum_tokens is None
            or self.cache_point_after is None
            or self.prefix_digest is None
        ):
            raise ValueError("eligible prompt-cache plans require a complete checkpoint")
        return self


def _anthropic_capability(
    pattern: str,
    minimum_tokens: int,
    *,
    one_hour: bool,
    provider: PromptCacheProvider,
) -> PromptCacheCapability:
    ttls = {PromptCacheTTL.FIVE_MINUTES}
    if one_hour:
        ttls.add(PromptCacheTTL.ONE_HOUR)
    return PromptCacheCapability(
        provider=provider,
        model_pattern=pattern,
        minimum_tokens=minimum_tokens,
        supported_ttls=frozenset(ttls),
        simplified_cache_points=(
            provider is PromptCacheProvider.BEDROCK_CONVERSE and "claude" in pattern
        ),
    )


def default_bedrock_capabilities() -> tuple[PromptCacheCapability, ...]:
    """Return explicit current capability data, ordered most-specific first."""
    anthropic_specs = (
        ("*claude-fable-5*", 512, True),
        ("*claude-mythos-5*", 512, True),
        ("*claude-mythos-preview*", 4_096, True),
        ("*claude-opus-5*", 512, True),
        ("*claude-opus-4-8*", 1_024, True),
        ("*claude-opus-4-7*", 4_096, True),
        ("*claude-opus-4-6*", 4_096, True),
        ("*claude-opus-4-5*", 4_096, True),
        ("*claude-sonnet-5*", 1_024, True),
        ("*claude-sonnet-4-6*", 1_024, True),
        ("*claude-sonnet-4-5*", 1_024, True),
        ("*claude-haiku-4-5*", 4_096, True),
        ("*claude-3-7-sonnet*", 1_024, False),
        ("*claude-3-5-sonnet*v2*", 1_024, False),
    )
    capabilities: list[PromptCacheCapability] = []
    for provider in (
        PromptCacheProvider.BEDROCK_CONVERSE,
        PromptCacheProvider.BEDROCK_ANTHROPIC_MESSAGES,
    ):
        capabilities.extend(
            _anthropic_capability(pattern, tokens, one_hour=one_hour, provider=provider)
            for pattern, tokens, one_hour in anthropic_specs
        )
    capabilities.extend(
        (
            PromptCacheCapability(
                provider=PromptCacheProvider.BEDROCK_CONVERSE,
                model_pattern="*nova-pro*",
                minimum_tokens=1_024,
                supported_ttls=frozenset({PromptCacheTTL.FIVE_MINUTES}),
            ),
            PromptCacheCapability(
                provider=PromptCacheProvider.BEDROCK_CONVERSE,
                model_pattern="*nova-lite*",
                minimum_tokens=1_536,
                supported_ttls=frozenset({PromptCacheTTL.FIVE_MINUTES}),
            ),
            PromptCacheCapability(
                provider=PromptCacheProvider.BEDROCK_CONVERSE,
                model_pattern="*nova-micro*",
                minimum_tokens=1_536,
                supported_ttls=frozenset({PromptCacheTTL.FIVE_MINUTES}),
            ),
        )
    )
    capabilities.extend(
        PromptCacheCapability(
            provider=PromptCacheProvider.BEDROCK_RESPONSES,
            model_pattern=f"*openai-gpt-5-6-{variant}*",
            minimum_tokens=1_024,
            supported_ttls=frozenset({PromptCacheTTL.THIRTY_MINUTES}),
        )
        for variant in ("sol", "terra", "luna")
    )
    return tuple(capabilities)


class PromptCachePlanner:
    """Plan a cache point without coupling to a provider request shape."""

    def __init__(
        self,
        capabilities: tuple[PromptCacheCapability, ...] | None = None,
    ) -> None:
        self._capabilities = capabilities or default_bedrock_capabilities()

    def plan(
        self,
        *,
        provider: PromptCacheProvider,
        model_id: str,
        segments: tuple[PromptSegment, ...],
        requested_ttl: PromptCacheTTL = PromptCacheTTL.FIVE_MINUTES,
        expected_requests_in_ttl: int = 2,
    ) -> PromptCachePlan:
        capability = self.capability(provider, model_id)
        if capability is None:
            return self._ineligible(provider, model_id, requested_ttl, "unsupported-model")
        if requested_ttl not in capability.supported_ttls:
            return self._ineligible(
                provider,
                model_id,
                requested_ttl,
                "unsupported-ttl",
                capability,
            )
        if expected_requests_in_ttl < 2:
            return self._ineligible(
                provider,
                model_id,
                requested_ttl,
                "insufficient-reuse",
                capability,
            )
        prefix: list[PromptSegment] = []
        for segment in segments:
            if not segment.stable:
                break
            prefix.append(segment)
        prefix_tokens = sum(item.token_count for item in prefix)
        if not prefix:
            return self._ineligible(
                provider,
                model_id,
                requested_ttl,
                "no-stable-prefix",
                capability,
            )
        if prefix_tokens < capability.minimum_tokens:
            return PromptCachePlan(
                eligible=False,
                reason="below-token-threshold",
                provider=provider,
                model_id=model_id,
                requested_ttl=requested_ttl,
                minimum_tokens=capability.minimum_tokens,
                prefix_tokens=prefix_tokens,
                simplified_cache_points=capability.simplified_cache_points,
            )
        prefix_digest = stable_content_digest(
            "|".join(segment.content_digest for segment in prefix)
        )
        return PromptCachePlan(
            eligible=True,
            reason="eligible",
            provider=provider,
            model_id=model_id,
            requested_ttl=requested_ttl,
            minimum_tokens=capability.minimum_tokens,
            prefix_tokens=prefix_tokens,
            cache_point_after=len(prefix) - 1,
            prefix_digest=prefix_digest,
            simplified_cache_points=capability.simplified_cache_points,
        )

    def capability(
        self,
        provider: PromptCacheProvider,
        model_id: str,
    ) -> PromptCacheCapability | None:
        lowered = model_id.lower().replace(".", "-").replace("_", "-")
        for capability in self._capabilities:
            if capability.provider is provider and fnmatchcase(lowered, capability.model_pattern):
                return capability
        return None

    @staticmethod
    def _ineligible(
        provider: PromptCacheProvider,
        model_id: str,
        ttl: PromptCacheTTL,
        reason: str,
        capability: PromptCacheCapability | None = None,
    ) -> PromptCachePlan:
        return PromptCachePlan(
            eligible=False,
            reason=reason,
            provider=provider,
            model_id=model_id,
            requested_ttl=ttl,
            minimum_tokens=capability.minimum_tokens if capability else None,
            simplified_cache_points=capability.simplified_cache_points if capability else False,
        )
