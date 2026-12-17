"""Pure transition rules for governed release promotion."""

from __future__ import annotations

from collections.abc import Mapping

from agentic_harness_delivery.cd.contracts.models import TERMINAL_STATES, PromotionState
from agentic_harness_delivery.cd.policy.errors import InvalidStateTransition

ALLOWED_TRANSITIONS: Mapping[PromotionState, frozenset[PromotionState]] = {
    PromotionState.REQUESTED: frozenset({PromotionState.RELEASE_VERIFIED, PromotionState.FAILED}),
    PromotionState.RELEASE_VERIFIED: frozenset({PromotionState.AUTHORIZED, PromotionState.FAILED}),
    PromotionState.AUTHORIZED: frozenset(
        {PromotionState.PRE_DEPLOY_GATES_PASSED, PromotionState.FAILED}
    ),
    PromotionState.PRE_DEPLOY_GATES_PASSED: frozenset(
        {
            PromotionState.ROLLBACK_POINT_CAPTURED,
            PromotionState.CANDIDATE_DEPLOYED,
            PromotionState.FAILED,
        }
    ),
    PromotionState.ROLLBACK_POINT_CAPTURED: frozenset(
        {
            PromotionState.CANDIDATE_DEPLOYED,
            PromotionState.ROLLING_BACK,
            PromotionState.FAILED,
        }
    ),
    PromotionState.CANDIDATE_DEPLOYED: frozenset(
        {
            PromotionState.POST_DEPLOY_GATES_PASSED,
            PromotionState.ROLLING_BACK,
            PromotionState.FAILED,
        }
    ),
    PromotionState.POST_DEPLOY_GATES_PASSED: frozenset(
        {
            PromotionState.PRE_PROMOTION_GATES_PASSED,
            PromotionState.ROLLING_BACK,
            PromotionState.FAILED,
        }
    ),
    PromotionState.PRE_PROMOTION_GATES_PASSED: frozenset(
        {
            PromotionState.CANDIDATE_PROMOTED,
            PromotionState.ROLLING_BACK,
            PromotionState.FAILED,
        }
    ),
    PromotionState.CANDIDATE_PROMOTED: frozenset(
        {
            PromotionState.OBSERVING,
            PromotionState.ROLLING_BACK,
            PromotionState.FAILED,
        }
    ),
    PromotionState.OBSERVING: frozenset(
        {
            PromotionState.FINALIZING,
            PromotionState.ROLLING_BACK,
            PromotionState.FAILED,
        }
    ),
    PromotionState.FINALIZING: frozenset(
        {
            PromotionState.SUCCEEDED,
            PromotionState.ROLLING_BACK,
            PromotionState.FAILED,
        }
    ),
    PromotionState.ROLLING_BACK: frozenset(
        {PromotionState.ROLLED_BACK, PromotionState.ROLLBACK_FAILED}
    ),
    PromotionState.SUCCEEDED: frozenset(),
    PromotionState.ROLLED_BACK: frozenset(),
    PromotionState.FAILED: frozenset(),
    PromotionState.ROLLBACK_FAILED: frozenset(),
    PromotionState.RECONCILIATION_REQUIRED: frozenset(),
}

# Recovery is an external, currently authorized operation. It cannot silently
# resume or re-execute this coordinator's original mutation sequence.
ALLOWED_TRANSITIONS = {
    state: targets | {PromotionState.RECONCILIATION_REQUIRED}
    if state not in TERMINAL_STATES
    else targets
    for state, targets in ALLOWED_TRANSITIONS.items()
}


def require_transition(current: PromotionState, target: PromotionState) -> None:
    """Raise unless ``current -> target`` is an explicitly allowed transition."""

    if target not in ALLOWED_TRANSITIONS[current]:
        raise InvalidStateTransition(f"cannot transition from {current.value} to {target.value}")


def is_terminal(state: PromotionState) -> bool:
    """Return whether ``state`` has no outgoing automatic transition."""

    return state in TERMINAL_STATES
