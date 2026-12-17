"""Focused tests for deterministic, content-free prompt quality governance."""

from __future__ import annotations

import pytest

from agentic_harness.shared.contracts import EvidenceEnvelope
from agentic_harness.shared.prompts import (
    PromptLifecycleEvidence,
    PromptPolicy,
    PromptPolicyViolation,
    PromptResolver,
    PromptSection,
    analyze_prompt,
    compose,
    estimate_tokens,
)


class _Store:
    def __init__(self, text: str) -> None:
        self.text = text
        self.read_count = 0

    def read(self, rel_path: str) -> tuple[str, str]:
        self.read_count += 1
        return self.text, f"local:{rel_path}"


class _Sink:
    def __init__(self) -> None:
        self.events: list[EvidenceEnvelope] = []

    def event(self, evidence: EvidenceEnvelope) -> None:
        self.events.append(evidence)


def test_token_estimate_is_deterministic_and_utf8_aware() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("1234") == 1
    assert estimate_tokens("12345") == 2
    assert estimate_tokens("é") == 1
    assert estimate_tokens("😀") == 1
    assert estimate_tokens("😀a") == 2


def test_analysis_counts_negative_repeated_and_conflicting_instructions() -> None:
    analysis = analyze_prompt(
        "\n".join(
            [
                "Always include evidence.",
                "Please include evidence.",
                "Never expose secrets.",
                "Do not expose secrets.",
                "Expose secrets.",
            ]
        )
    )

    assert analysis.negative_directive_count == 2
    assert analysis.repeated_instruction_count == 2
    assert analysis.conflicting_instruction_count == 1
    assert analysis.compliant is False
    assert {finding.code for finding in analysis.findings} == {
        "repeated_instruction_budget_exceeded",
        "conflicting_instruction_budget_exceeded",
    }


def test_policy_enforces_total_default_and_named_section_budgets() -> None:
    sections = [
        PromptSection.of("role", "12345678"),
        PromptSection.of("task", "123456789012"),
    ]
    policy = PromptPolicy(
        max_total_tokens=4,
        max_section_tokens=2,
        section_token_budgets={"task": 4},
    )

    analysis = policy.analyze(
        "\n\n".join(section.text for section in sections),
        sections=sections,
    )

    assert analysis.estimated_tokens == 6
    assert [
        (item.section, item.estimated_tokens, item.token_budget, item.within_budget)
        for item in analysis.sections
    ] == [
        ("role", 2, 2, True),
        ("task", 3, 4, True),
    ]
    assert [finding.code for finding in analysis.findings] == ["total_token_budget_exceeded"]
    assert analysis.compliant is False


def test_findings_are_bounded_and_content_free() -> None:
    secret = "customer-secret-value"
    sections = [PromptSection.of(f"unsafe name {index} {secret}", "12345678") for index in range(4)]
    policy = PromptPolicy(
        max_section_tokens=0,
        max_findings=2,
        max_repeated_instructions=100,
    )

    analysis = policy.analyze("\n".join(section.text for section in sections), sections=sections)
    serialized = analysis.model_dump_json()

    assert len(analysis.findings) == 2
    assert analysis.findings_truncated is True
    assert all(finding.section in {"section-0", "section-1"} for finding in analysis.findings)
    assert secret not in serialized
    assert "12345678" not in serialized


def test_compose_policy_violation_is_content_free_and_not_optional_by_accident() -> None:
    secret = "TOP-SECRET-PROMPT-BODY"
    policy = PromptPolicy(max_total_tokens=1)

    with pytest.raises(PromptPolicyViolation) as raised:
        compose(
            "quality",
            [PromptSection.of("role", secret)],
            quality_policy=policy,
        )

    assert secret not in str(raised.value)
    assert secret not in raised.value.analysis.model_dump_json()

    artifact = compose("quality", [PromptSection.of("role", secret)])
    assert artifact.text == secret


def test_optional_compose_lifecycle_contains_no_prompt_content() -> None:
    secret = "private prompt material"
    sink = _Sink()

    artifact = compose(
        "quality",
        [PromptSection.of("role", secret)],
        quality_policy=PromptPolicy(max_total_tokens=100),
        lifecycle_hook=PromptLifecycleEvidence(sink),
    )

    assert artifact.text == secret
    assert [event.event_type for event in sink.events] == [
        "prompt.quality.checked",
        "prompt.composed",
    ]
    serialized = "\n".join(event.model_dump_json() for event in sink.events)
    assert secret not in serialized
    assert sink.events[0].attribute("reason_code") == "quality_policy_compliant"


def test_resolver_enforces_before_cache_and_preserves_cache_on_success() -> None:
    rejected_store = _Store("Never expose secrets. Expose secrets.")
    rejected = PromptResolver(
        rejected_store,
        active_versions={"quality": "v1"},
        quality_policy=PromptPolicy(),
    )

    with pytest.raises(PromptPolicyViolation):
        rejected.resolve("quality")
    with pytest.raises(PromptPolicyViolation):
        rejected.resolve("quality")
    assert rejected_store.read_count == 2

    accepted_store = _Store("Return a structured result.")
    accepted = PromptResolver(
        accepted_store,
        active_versions={"quality": "v1"},
        quality_policy=PromptPolicy(max_total_tokens=100),
    )
    first = accepted.resolve("quality")
    second = accepted.resolve("quality")

    assert first is second
    assert accepted_store.read_count == 1
