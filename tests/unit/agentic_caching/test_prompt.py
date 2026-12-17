from __future__ import annotations

from agentic_harness.execution.cache import (
    PromptCachePlanner,
    PromptCacheProvider,
    PromptCacheTTL,
    PromptSegment,
    PromptSegmentKind,
    stable_content_digest,
)


def segment(kind: PromptSegmentKind, tokens: int, *, stable: bool = True) -> PromptSegment:
    return PromptSegment(
        kind=kind,
        token_count=tokens,
        content_digest=stable_content_digest(f"{kind.value}:{tokens}:{stable}"),
        stable=stable,
    )


def test_haiku_45_requires_4096_tokens_and_supports_one_hour() -> None:
    planner = PromptCachePlanner()
    below = planner.plan(
        provider=PromptCacheProvider.BEDROCK_CONVERSE,
        model_id="us.anthropic.claude-haiku-4-5-20251001-v1:0",
        segments=(segment(PromptSegmentKind.SYSTEM, 4_095),),
        requested_ttl=PromptCacheTTL.ONE_HOUR,
    )
    eligible = planner.plan(
        provider=PromptCacheProvider.BEDROCK_CONVERSE,
        model_id="us.anthropic.claude-haiku-4-5-20251001-v1:0",
        segments=(segment(PromptSegmentKind.SYSTEM, 4_096),),
        requested_ttl=PromptCacheTTL.ONE_HOUR,
    )
    assert not below.eligible
    assert below.reason == "below-token-threshold"
    assert eligible.eligible
    assert eligible.cache_point_after == 0
    assert eligible.simplified_cache_points


def test_dynamic_content_stops_the_cacheable_prefix() -> None:
    planner = PromptCachePlanner()
    plan = planner.plan(
        provider=PromptCacheProvider.BEDROCK_ANTHROPIC_MESSAGES,
        model_id="global.anthropic.claude-sonnet-4-6",
        segments=(
            segment(PromptSegmentKind.SYSTEM, 1_500),
            segment(PromptSegmentKind.TOOL_DEFINITIONS, 600),
            segment(PromptSegmentKind.DYNAMIC_CONTEXT, 10_000, stable=False),
            segment(PromptSegmentKind.REFERENCE, 10_000),
        ),
    )
    assert plan.eligible
    assert plan.prefix_tokens == 2_100
    assert plan.cache_point_after == 1
    assert not plan.simplified_cache_points


def test_current_claude_families_and_sonnet_46_thresholds() -> None:
    planner = PromptCachePlanner()
    fable = planner.plan(
        provider=PromptCacheProvider.BEDROCK_CONVERSE,
        model_id="anthropic.claude-fable-5",
        segments=(segment(PromptSegmentKind.SYSTEM, 512),),
        requested_ttl=PromptCacheTTL.ONE_HOUR,
    )
    sonnet = planner.plan(
        provider=PromptCacheProvider.BEDROCK_CONVERSE,
        model_id="anthropic.claude-sonnet-4-6",
        segments=(segment(PromptSegmentKind.SYSTEM, 1_024),),
        requested_ttl=PromptCacheTTL.ONE_HOUR,
    )
    opus_48 = planner.plan(
        provider=PromptCacheProvider.BEDROCK_CONVERSE,
        model_id="anthropic.claude-opus-4-8",
        segments=(segment(PromptSegmentKind.SYSTEM, 1_024),),
        requested_ttl=PromptCacheTTL.ONE_HOUR,
    )
    assert fable.eligible
    assert sonnet.eligible
    assert opus_48.eligible


def test_planner_refuses_unsupported_ttl_low_reuse_and_model() -> None:
    planner = PromptCachePlanner()
    older = planner.plan(
        provider=PromptCacheProvider.BEDROCK_CONVERSE,
        model_id="anthropic.claude-3-7-sonnet-20250219-v1:0",
        segments=(segment(PromptSegmentKind.SYSTEM, 2_000),),
        requested_ttl=PromptCacheTTL.ONE_HOUR,
    )
    low_reuse = planner.plan(
        provider=PromptCacheProvider.BEDROCK_CONVERSE,
        model_id="anthropic.claude-sonnet-4-6",
        segments=(segment(PromptSegmentKind.SYSTEM, 2_048),),
        expected_requests_in_ttl=1,
    )
    unsupported = planner.plan(
        provider=PromptCacheProvider.BEDROCK_CONVERSE,
        model_id="unknown.model",
        segments=(segment(PromptSegmentKind.SYSTEM, 10_000),),
    )
    assert older.reason == "unsupported-ttl"
    assert low_reuse.reason == "insufficient-reuse"
    assert unsupported.reason == "unsupported-model"


def test_nova_converse_requires_explicit_cache_points() -> None:
    plan = PromptCachePlanner().plan(
        provider=PromptCacheProvider.BEDROCK_CONVERSE,
        model_id="amazon.nova-lite-v1:0",
        segments=(segment(PromptSegmentKind.SYSTEM, 1_536),),
    )
    assert plan.eligible
    assert not plan.simplified_cache_points


def test_gpt_56_responses_uses_30_minute_explicit_ttl() -> None:
    planner = PromptCachePlanner()
    eligible = planner.plan(
        provider=PromptCacheProvider.BEDROCK_RESPONSES,
        model_id="openai.gpt-5.6-sol",
        segments=(segment(PromptSegmentKind.SYSTEM, 1_024),),
        requested_ttl=PromptCacheTTL.THIRTY_MINUTES,
    )
    wrong_ttl = planner.plan(
        provider=PromptCacheProvider.BEDROCK_RESPONSES,
        model_id="openai.gpt-5.6-sol",
        segments=(segment(PromptSegmentKind.SYSTEM, 1_024),),
        requested_ttl=PromptCacheTTL.FIVE_MINUTES,
    )
    assert eligible.eligible
    assert not eligible.simplified_cache_points
    assert wrong_ttl.reason == "unsupported-ttl"


def test_prefix_digest_is_stable_and_changes_with_order() -> None:
    planner = PromptCachePlanner()
    system = segment(PromptSegmentKind.SYSTEM, 1_024)
    tools = segment(PromptSegmentKind.TOOL_DEFINITIONS, 1_024)
    first = planner.plan(
        provider=PromptCacheProvider.BEDROCK_CONVERSE,
        model_id="anthropic.claude-sonnet-4-6",
        segments=(system, tools),
    )
    again = planner.plan(
        provider=PromptCacheProvider.BEDROCK_CONVERSE,
        model_id="anthropic.claude-sonnet-4-6",
        segments=(system, tools),
    )
    reordered = planner.plan(
        provider=PromptCacheProvider.BEDROCK_CONVERSE,
        model_id="anthropic.claude-sonnet-4-6",
        segments=(tools, system),
    )
    assert first.prefix_digest == again.prefix_digest
    assert first.prefix_digest != reordered.prefix_digest
