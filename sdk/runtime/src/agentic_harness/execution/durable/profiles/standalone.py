"""Dependency-light local adoption profile."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness.execution.durable.integrations import AuthorityGate, TransitionProvider
from agentic_harness.execution.durable.replay import PermitAllAuthorityGate


@dataclass(frozen=True, slots=True)
class StandaloneProfile:
    """Local profile that still requires Orchestration to select transitions."""

    transitions: TransitionProvider
    authority: AuthorityGate = PermitAllAuthorityGate()


__all__ = ["StandaloneProfile"]
