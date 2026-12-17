"""Static adoption enforcement for context-sensitive call sites."""

from __future__ import annotations

from pathlib import Path

import pytest

from agentic_harness_testing import (
    ContextBoundaryCallError,
    ContextBoundaryCallRule,
    validate_context_boundary_calls,
)


def _rule() -> ContextBoundaryCallRule:
    return ContextBoundaryCallRule(
        kind="model",
        call_names=frozenset({"converse", "_llm_converse"}),
    )


def test_context_boundary_scan_accepts_explicit_proof(tmp_path: Path) -> None:
    source = tmp_path / "app"
    source.mkdir()
    (source / "agent.py").write_text(
        "def run(call, proof):\n"
        "    return call.converse(messages=[], context_boundary=proof)\n",
        encoding="utf-8",
    )

    assert (
        validate_context_boundary_calls(
            (source,),
            (_rule(),),
            repository_root=tmp_path,
        )
        == ()
    )


def test_context_boundary_scan_rejects_undeclared_dynamic_call(tmp_path: Path) -> None:
    source = tmp_path / "app"
    source.mkdir()
    (source / "agent.py").write_text(
        "def run(_llm_converse):\n"
        "    return _llm_converse(messages=[])\n",
        encoding="utf-8",
    )

    with pytest.raises(ContextBoundaryCallError, match="without context_boundary="):
        validate_context_boundary_calls(
            (source,),
            (_rule(),),
            repository_root=tmp_path,
        )
