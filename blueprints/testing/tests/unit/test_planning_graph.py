"""Tests for deterministic dependency graph behavior."""

import pytest

from agentic_harness_testing.planning import DependencyGraph, DependencyGraphError


def test_dependency_closure_is_complete_and_stably_topological() -> None:
    graph = DependencyGraph(
        {
            "routing": ("gateway", "registry"),
            "registry": ("contracts",),
            "gateway": ("identity", "contracts"),
            "identity": ("contracts",),
            "contracts": (),
        }
    )

    assert graph.closure(("routing",)) == (
        "contracts",
        "identity",
        "gateway",
        "registry",
        "routing",
    )
    assert graph.closure(("registry", "gateway")) == (
        "contracts",
        "identity",
        "gateway",
        "registry",
    )


def test_dependency_graph_rejects_unknown_nodes_and_cycles() -> None:
    with pytest.raises(DependencyGraphError, match="unknown dependency"):
        DependencyGraph({"cache": ("identity",)})

    with pytest.raises(DependencyGraphError, match="cycle detected"):
        DependencyGraph({"cache": ("identity",), "identity": ("cache",)})


def test_topological_subset_must_be_dependency_complete() -> None:
    graph = DependencyGraph({"contracts": (), "config": ("contracts",)})

    with pytest.raises(DependencyGraphError, match="not dependency-complete"):
        graph.topological_order(("config",))
