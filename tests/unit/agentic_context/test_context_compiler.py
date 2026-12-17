"""Context Compiler security, tactics, prompt integration, and extensibility."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from agentic_harness.shared.context import (
    AllowAllContextAuthorizer,
    CallableContextTactic,
    ContextCompilationError,
    ContextCompilationPlan,
    ContextCompiler,
    ContextDestination,
    ContextFragment,
    ContextLifecycleEvidence,
    ContextSourceKind,
    ContextSourceRef,
    ContextTacticResult,
    ContextTacticSpec,
    ContextTrustLevel,
    DelegationManifest,
    InstructionAuthority,
)
from agentic_harness.shared.prompts import (
    PromptArtifact,
    PromptSlotSpec,
    compile_runtime_prompt,
    content_hash,
)

NOW = datetime(2026, 10, 6, tzinfo=UTC)


def _fragment(
    identifier: str,
    content,
    *,
    slot: str = "state",
    kind: ContextSourceKind = ContextSourceKind.APPLICATION,
    trust: ContextTrustLevel = ContextTrustLevel.TRUSTED,
    sensitivity: frozenset[str] = frozenset(),
    occurred_at: datetime = NOW,
    valid_until: datetime | None = None,
    supersedes: tuple[str, ...] = (),
) -> ContextFragment:
    return ContextFragment(
        fragment_id=identifier,
        source=ContextSourceRef(source_id=f"source-{identifier}", kind=kind),
        slot=slot,
        content=content,
        trust=trust,
        sensitivity=sensitivity,
        instruction_authority=InstructionAuthority.DATA,
        occurred_at=occurred_at,
        valid_until=valid_until,
        supersedes=supersedes,
    )


def _plan(
    *,
    allowed_slots: tuple[str, ...] = ("state",),
    allowed_fields: dict[str, tuple[str, ...]] | None = None,
    allowed_sensitivity: frozenset[str] = frozenset(),
    tactics: tuple[ContextTacticSpec, ...] = (),
    require_authorization: bool = True,
) -> ContextCompilationPlan:
    return ContextCompilationPlan(
        plan_id="test-plan",
        manifest=DelegationManifest(
            manifest_id="test-manifest",
            destination=ContextDestination(
                component="test-agent",
                purpose="test",
                allowed_slots=allowed_slots,
                allowed_fields=allowed_fields or {},
                allowed_sensitivity=allowed_sensitivity,
            ),
            allowed_source_kinds=frozenset({ContextSourceKind.APPLICATION}),
            require_authorization=require_authorization,
        ),
        tactics=tactics,
    )


def test_compiler_authorizes_projects_deduplicates_and_emits_bounded_view() -> None:
    compiler = ContextCompiler(authorizer=AllowAllContextAuthorizer())
    plan = _plan(
        allowed_fields={"state": ("decision", "score")},
        tactics=(ContextTacticSpec(name="deterministic_compaction"),),
    )

    view = compiler.compile(
        plan,
        (
            _fragment("old", {"decision": " APPROVED ", "score": 9, "pii": "remove"}),
            _fragment(
                "new",
                {"decision": " APPROVED ", "score": 9, "pii": "remove"},
                supersedes=("old",),
            ),
        ),
        now=NOW,
    )

    assert view.destination == "test-agent"
    assert len(view.sections) == 1
    assert view.sections[0].text == '{"decision":"APPROVED","score":9}'
    assert view.evidence.input_fragments == 2
    assert view.evidence.output_fragments == 1
    assert view.evidence.dropped_fragments == 1
    assert "structured_projection" in view.evidence.tactic_names
    assert "pii" not in view.sections[0].text


@pytest.mark.parametrize(
    ("fragment", "reason"),
    [
        (_fragment("slot", {}, slot="secret"), "slot_not_allowed"),
        (
            _fragment("source", {}, kind=ContextSourceKind.MEMORY),
            "source_not_allowed",
        ),
        (
            _fragment("trust", {}, trust=ContextTrustLevel.UNTRUSTED),
            "insufficient_trust",
        ),
        (
            _fragment(
                "expired",
                {},
                occurred_at=NOW - timedelta(seconds=2),
                valid_until=NOW - timedelta(seconds=1),
            ),
            "fragment_expired",
        ),
        (
            _fragment("sensitive", {}, sensitivity=frozenset({"pii"})),
            "sensitivity_not_allowed",
        ),
    ],
)
def test_compiler_fails_closed_at_security_boundary(fragment, reason) -> None:
    compiler = ContextCompiler(authorizer=AllowAllContextAuthorizer())

    with pytest.raises(ContextCompilationError) as exc:
        compiler.compile(_plan(), (fragment,), now=NOW)

    assert exc.value.reason_code == reason


def test_authorization_is_required_before_tactics_or_rendering() -> None:
    class Deny:
        def authorize(self, manifest, fragment) -> bool:
            return False

    with pytest.raises(ContextCompilationError, match="authorization_denied"):
        ContextCompiler(authorizer=Deny()).compile(_plan(), (_fragment("one", "secret"),), now=NOW)


def test_rolling_window_keeps_latest_fragments() -> None:
    plan = _plan(
        tactics=(
            ContextTacticSpec(
                name="rolling_window",
                options={"max_fragments_per_slot": 2},
            ),
        )
    )
    fragments = tuple(
        _fragment(
            str(index),
            f"message-{index}",
            occurred_at=NOW + timedelta(seconds=index),
        )
        for index in range(4)
    )

    view = ContextCompiler(authorizer=AllowAllContextAuthorizer()).compile(
        plan,
        fragments,
        now=NOW,
    )

    assert view.sections[0].fragment_ids == ("2", "3")
    assert view.evidence.dropped_fragments == 2


def test_consumer_can_register_model_or_domain_specific_tactic() -> None:
    def summarize(fragments, destination, spec):
        summary = _fragment("summary", {"count": len(fragments)})
        return ContextTacticResult(fragments=(summary,), transformed=len(fragments))

    compiler = ContextCompiler(
        authorizer=AllowAllContextAuthorizer(),
        tactics=(CallableContextTactic("hierarchical_summarization", summarize),),
    )
    plan = _plan(tactics=(ContextTacticSpec(name="hierarchical_summarization"),))

    view = compiler.compile(plan, (_fragment("one", "a"), _fragment("two", "b")), now=NOW)

    assert view.sections[0].text == '{"count":2}'
    assert view.evidence.transformed_fragments == 2


def test_prompt_assembly_keeps_static_prefix_and_inserts_compiled_context() -> None:
    prompt = PromptArtifact(
        name="quality",
        version="v1",
        text="You are a reviewer.\n\n{{context:state}}",
        sha256=content_hash("You are a reviewer.\n\n{{context:state}}"),
        source="local:test",
    )
    view = ContextCompiler(authorizer=AllowAllContextAuthorizer()).compile(
        _plan(),
        (_fragment("one", {"decision": "APPROVED"}),),
        now=NOW,
    )

    compiled = compile_runtime_prompt(
        prompt,
        view,
        (PromptSlotSpec(context_slot="state"),),
    )

    assert compiled.cacheable_prefix == prompt.text
    assert compiled.source_prompt_ref == prompt.ref
    assert compiled.context_view_ref == view.view_ref
    assert '{"decision":"APPROVED"}' in compiled.text
    assert "{{context:state}}" not in compiled.text


def test_compilation_evidence_is_content_free_and_best_effort() -> None:
    class Sink:
        def __init__(self) -> None:
            self.envelopes = []

        def event(self, envelope) -> None:
            self.envelopes.append(envelope)

    sink = Sink()
    compiler = ContextCompiler(
        authorizer=AllowAllContextAuthorizer(),
        evidence_hook=ContextLifecycleEvidence(sink),
    )

    view = compiler.compile(
        _plan(),
        (_fragment("one", "borrower@example.com secret consumer context"),),
        now=NOW,
    )

    assert len(sink.envelopes) == 1
    serialized = sink.envelopes[0].model_dump_json()
    assert sink.envelopes[0].event_type == "context.compilation.completed"
    assert view.digest not in serialized
    assert "borrower@example.com" not in serialized
    assert "secret consumer context" not in serialized
