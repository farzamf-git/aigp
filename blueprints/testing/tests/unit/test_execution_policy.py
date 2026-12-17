"""Tests for deterministic execution and mutation guards."""

from pathlib import Path

import pytest

from agentic_harness_testing.contracts import (
    ExecutionContext,
    ProbeDefinition,
    RunnerKind,
    SideEffectClass,
)
from agentic_harness_testing.execution import (
    ExecutionDeniedError,
    ExecutionPolicy,
    MutationGuard,
)


def _context(*, apply: bool = False) -> ExecutionContext:
    return ExecutionContext(
        run_id="run-1",
        plan_digest="a" * 64,
        apply=apply,
        artifact_root=str(Path("build/test")),
    )


def _probe(
    *,
    side_effect: SideEffectClass = SideEffectClass.NONE,
    idempotency_key_ref: str | None = None,
) -> ProbeDefinition:
    return ProbeDefinition(
        probe_id="probe-1",
        title="probe",
        owner="testing",
        phase="local",
        runner_kind=RunnerKind.ADAPTER,
        runner_ref="probe",
        side_effect=side_effect,
        idempotency_key_ref=idempotency_key_ref,
    )


def test_read_only_is_allowed_but_mutation_requires_apply_and_policy() -> None:
    guard = MutationGuard(ExecutionPolicy(allow_aws_mutations=True))

    guard.require(_probe(side_effect=SideEffectClass.READ_ONLY), _context())
    with pytest.raises(ExecutionDeniedError, match="apply enabled"):
        guard.require(
            _probe(
                side_effect=SideEffectClass.AWS_MUTATION,
                idempotency_key_ref="deployment-id",
            ),
            _context(),
        )


def test_mutation_requires_idempotency_key_by_default() -> None:
    guard = MutationGuard(ExecutionPolicy(allow_aws_mutations=True))

    with pytest.raises(ExecutionDeniedError, match="idempotency key"):
        guard.require(
            _probe(side_effect=SideEffectClass.AWS_MUTATION),
            _context(apply=True),
        )


def test_aws_and_business_grants_are_independent() -> None:
    guard = MutationGuard(
        ExecutionPolicy(
            allow_aws_mutations=True,
            allow_business_side_effects=False,
        )
    )
    guard.require(
        _probe(
            side_effect=SideEffectClass.AWS_MUTATION,
            idempotency_key_ref="deployment-id",
        ),
        _context(apply=True),
    )
    with pytest.raises(ExecutionDeniedError, match="business side effects"):
        guard.require(
            _probe(
                side_effect=SideEffectClass.BUSINESS,
                idempotency_key_ref="journey-id",
            ),
            _context(apply=True),
        )


def test_commands_require_an_exact_allow_list_match() -> None:
    guard = MutationGuard(ExecutionPolicy(allowed_commands=frozenset({"python"})))

    guard.require_command("python")
    with pytest.raises(ExecutionDeniedError, match="not allowed"):
        guard.require_command("/bin/sh")
