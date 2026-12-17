"""Runtime proof and strategy contracts for always-on context compilation."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agentic_harness.shared.context import (
    ContextBoundaryDisposition,
    ContextBoundaryProof,
    ContextStrategyConfig,
    ContextTacticSpec,
)


def test_compiled_boundary_proof_binds_view_and_rejects_replay() -> None:
    view = SimpleNamespace(view_ref="context/plan/v1@abc", digest="a" * 64)

    proof = ContextBoundaryProof.from_view("consumer.a2a.eligibility", view)

    assert proof.disposition is ContextBoundaryDisposition.COMPILED
    assert proof.evidence_attributes()["context_view_ref"] == view.view_ref
    proof.require_boundary("consumer.a2a.eligibility")
    with pytest.raises(ValueError, match="not 'consumer.a2a.quality'"):
        proof.require_boundary("consumer.a2a.quality")


def test_no_dynamic_context_requires_reviewed_rationale() -> None:
    proof = ContextBoundaryProof.no_dynamic_context(
        "consumer.a2a.extractor",
        rationale="The handoff contains only an opaque document reference.",
    )

    assert proof.disposition is ContextBoundaryDisposition.NO_DYNAMIC_CONTEXT
    assert "context_view_ref" not in proof.evidence_attributes()
    with pytest.raises(ValueError, match="at least 20 characters"):
        ContextBoundaryProof.no_dynamic_context(
            "consumer.a2a.extractor",
            rationale="too short",
        )


def test_strategy_uses_explicit_tactics_or_profile_defaults() -> None:
    inherited = ContextStrategyConfig(profile="rolling-conversation")
    explicit = ContextStrategyConfig(
        profile="exact-secure",
        tactics=(ContextTacticSpec(name="rolling_window"),),
    )

    assert inherited.resolved_tactics()[0].name == "rolling_window"
    assert explicit.resolved_tactics() == (ContextTacticSpec(name="rolling_window"),)
    with pytest.raises(ValueError, match="duplicate tactic"):
        ContextStrategyConfig(
            profile="exact-secure",
            tactics=(
                ContextTacticSpec(name="rolling_window"),
                ContextTacticSpec(name="rolling_window"),
            ),
        )
