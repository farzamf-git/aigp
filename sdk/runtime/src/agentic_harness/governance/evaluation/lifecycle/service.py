"""Provider-neutral lifecycle deletion with owner-defined wait semantics."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agentic_harness.governance.evaluation.lifecycle.models import (
    EvaluationResourceKind,
    EvaluationResourceRef,
    EvaluationTeardownPlan,
)


@runtime_checkable
class EvaluationLifecyclePort(Protocol):
    """Delete one exact managed resource and wait for confirmed absence."""

    def delete_and_wait(self, resource: EvaluationResourceRef) -> None: ...


_DELETE_ORDER = {
    EvaluationResourceKind.AB_TEST: 0,
    EvaluationResourceKind.RECOMMENDATION: 1,
    EvaluationResourceKind.BATCH_EVALUATION: 2,
    EvaluationResourceKind.BEDROCK_EVALUATION_JOB: 3,
    EvaluationResourceKind.ONLINE_CONFIG: 4,
    EvaluationResourceKind.EVALUATOR: 5,
    EvaluationResourceKind.CONFIGURATION_BUNDLE: 6,
    EvaluationResourceKind.DATASET: 7,
}


def execute_evaluation_teardown(
    plan: EvaluationTeardownPlan,
    *,
    lifecycle: EvaluationLifecyclePort,
) -> tuple[EvaluationResourceRef, ...]:
    """Delete exact manifest resources in dependency order, failing closed."""

    ordered = tuple(sorted(plan.resources, key=lambda item: _DELETE_ORDER[item.kind]))
    for resource in ordered:
        lifecycle.delete_and_wait(resource)
    return ordered


__all__ = ["EvaluationLifecyclePort", "execute_evaluation_teardown"]
