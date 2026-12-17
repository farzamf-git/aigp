"""Focused identity-aware observability tests for the Prompt capability."""

from __future__ import annotations

import pytest

from agentic_harness.shared.contracts import EvidenceEnvelope, SafeReference
from agentic_harness.shared.prompts import (
    PromptLifecycleEvidence,
    PromptResolver,
    PromptSection,
    PromptStoreError,
    compose,
)


class _Sink:
    def __init__(self) -> None:
        self.events: list[EvidenceEnvelope] = []

    def event(self, evidence: EvidenceEnvelope) -> None:
        self.events.append(evidence)


class _Store:
    def __init__(self, *, text: str | None = None, error: str | None = None) -> None:
        self.text = text
        self.error = error

    def read(self, rel_path: str) -> tuple[str, str]:
        if self.error is not None:
            raise PromptStoreError(self.error)
        assert self.text is not None
        return self.text, f"s3://secret-bucket/{rel_path}@secret-version"


def _journey_reference() -> SafeReference:
    return SafeReference(
        value="opaque-journey-reference",
        kind="journey",
        purpose="telemetry",
        environment="test",
        security_domain="unit",
    )


def test_prompt_compose_and_resolution_emit_payload_free_lifecycle_evidence() -> None:
    sink = _Sink()
    evidence = PromptLifecycleEvidence(sink)
    reference = _journey_reference()

    artifact = compose(
        "quality",
        [PromptSection.of("role", "secret system prompt")],
        lifecycle_hook=evidence,
        references=(reference,),
    )
    resolver = PromptResolver(
        _Store(error="credential=top-secret"),
        fallback=_Store(text="private fallback prompt"),
        active_versions={"quality": "v1"},
        lifecycle_hook=evidence,
    )
    first = resolver.resolve("quality", references=(reference,))
    second = resolver.resolve("quality", references=(reference,))

    assert artifact.text == "secret system prompt"
    assert first is second
    assert [item.event_type for item in sink.events] == [
        "prompt.composed",
        "prompt.resolve.completed",
        "prompt.resolve.completed",
    ]
    assert sink.events[1].attribute("fallback_used") is True
    assert sink.events[2].attribute("cache_hit") is True
    assert all(item.references == (reference,) for item in sink.events)

    serialized = "\n".join(item.model_dump_json() for item in sink.events)
    assert "secret system prompt" not in serialized
    assert "private fallback prompt" not in serialized
    assert "secret-bucket" not in serialized
    assert "secret-version" not in serialized
    assert "credential=top-secret" not in serialized


def test_prompt_failure_uses_reason_code_and_telemetry_is_fail_open() -> None:
    sink = _Sink()
    resolver = PromptResolver(
        _Store(error="sensitive backend exception"),
        active_versions={"quality": "v1"},
        lifecycle_hook=PromptLifecycleEvidence(sink),
    )

    with pytest.raises(PromptStoreError):
        resolver.resolve("quality")

    event = sink.events[-1]
    assert event.event_type == "prompt.resolve.failed"
    assert event.attribute("reason_code") == "primary_unavailable"
    assert "sensitive backend exception" not in event.model_dump_json()

    class _BrokenHook:
        def lifecycle(self, *_args, **_kwargs):
            raise RuntimeError("telemetry unavailable")

    artifact = compose(
        "quality",
        [PromptSection.of("role", "still resolves")],
        lifecycle_hook=_BrokenHook(),
    )
    assert artifact.text == "still resolves"
