"""Explicit Temporal Workflow ID conflict/reuse policy mapping."""


def workflow_id_policies(
    conflict_policy: str,
    reuse_policy: str,
) -> dict:
    """Map stable AIGP names to Temporal SDK enums lazily."""

    from temporalio.common import (
        WorkflowIDConflictPolicy,
        WorkflowIDReusePolicy,
    )

    conflicts = {
        "fail": WorkflowIDConflictPolicy.FAIL,
        "use_existing": WorkflowIDConflictPolicy.USE_EXISTING,
        "terminate_existing": WorkflowIDConflictPolicy.TERMINATE_EXISTING,
    }
    reuse = {
        "allow_duplicate": WorkflowIDReusePolicy.ALLOW_DUPLICATE,
        "allow_duplicate_failed_only": (WorkflowIDReusePolicy.ALLOW_DUPLICATE_FAILED_ONLY),
        "reject_duplicate": WorkflowIDReusePolicy.REJECT_DUPLICATE,
    }
    try:
        return {
            "id_conflict_policy": conflicts[conflict_policy],
            "id_reuse_policy": reuse[reuse_policy],
        }
    except KeyError as exc:
        raise ValueError(f"unsupported Temporal workflow id policy: {exc}") from exc


__all__ = ["workflow_id_policies"]
