"""PhaseGraph model: eligibility, no-repeat, terminal, ordering, validation."""

import pytest

from agentic_harness.execution.orchestration import OrchestrationOutcome, PhaseGraph, Step


class _Rec:
    def __init__(self, **kw):
        self.application_data = kw.get("application_data")
        self.decision = kw.get("decision")


def _consumer_graph() -> PhaseGraph:
    return PhaseGraph(
        [
            Step("extraction", "extract", precondition=lambda r: True),
            Step("enrichment", "enrich", precondition=lambda r: r.application_data is not None),
            Step("assessment", "assess", precondition=lambda r: r.application_data is not None),
            Step("output", "output", precondition=lambda r: r.decision is not None),
            Step("quality", "quality", precondition=lambda r: True, terminal=True),
        ]
    )


def test_order_is_single_source_of_truth():
    assert _consumer_graph().order == (
        "extraction",
        "enrichment",
        "assessment",
        "output",
        "quality",
    )


def test_terminal_step():
    assert _consumer_graph().terminal_step.id == "quality"


def test_eligibility_at_start():
    elig = {s.id for s in _consumer_graph().eligible(_Rec(), set())}
    assert elig == {"extraction", "quality"}


def test_eligibility_with_application_data_and_done():
    elig = {
        s.id for s in _consumer_graph().eligible(_Rec(application_data=object()), {"extraction"})
    }
    assert elig == {"enrichment", "assessment", "quality"}


def test_output_needs_decision():
    g = _consumer_graph()
    assert "output" not in {s.id for s in g.eligible(_Rec(application_data=object()), set())}
    assert "output" in {
        s.id for s in g.eligible(_Rec(application_data=object(), decision=object()), set())
    }


def test_no_repeat():
    elig = {
        s.id
        for s in _consumer_graph().eligible(
            _Rec(application_data=object()), {"extraction", "assessment"}
        )
    }
    assert "assessment" not in elig


def test_next_step_and_remaining_positional():
    g = _consumer_graph()
    assert g.next_step({"extraction"}) == "enrichment"
    assert g.remaining({"extraction", "enrichment"}) == ["assessment", "output", "quality"]
    assert g.next_step(set(g.order)) is None


def test_rejects_duplicate_ids():
    with pytest.raises(ValueError, match="unique"):
        PhaseGraph(
            [Step("a", "", precondition=lambda r: True), Step("a", "", precondition=lambda r: True)]
        )


def test_rejects_multiple_terminals():
    with pytest.raises(ValueError, match="at most one terminal"):
        PhaseGraph(
            [
                Step("a", "", precondition=lambda r: True, terminal=True),
                Step("b", "", precondition=lambda r: True, terminal=True),
            ]
        )


def test_rejects_empty_graph():
    with pytest.raises(ValueError, match="at least one step"):
        PhaseGraph([])


def test_step_rejects_empty_id():
    with pytest.raises(ValueError, match="non-empty"):
        Step("", "", precondition=lambda r: True)


def test_step_is_immutable():
    step = Step("a", "A", precondition=lambda r: True)
    with pytest.raises(Exception):  # noqa: B017 - frozen dataclass
        step.id = "b"


def test_outcome_is_immutable_and_records_order():
    outcome = OrchestrationOutcome(completed=("a", "b"), terminal_reason="sequential_complete")
    assert outcome.ran("a") and not outcome.ran("z")
    with pytest.raises(Exception):  # noqa: B017 - frozen model
        outcome.completed = ("x",)
