"""Portable queue behavior applied after authorization."""

from __future__ import annotations

from agentic_harness.governance.hitl.contracts import ReviewQueueQuery, ReviewTask


def normalize_queue_query(query: ReviewQueueQuery, *, maximum_page_size: int) -> ReviewQueueQuery:
    """Clamp a caller request to the deployment-owned page-size ceiling."""

    if maximum_page_size < 1 or maximum_page_size > 100:
        raise ValueError("maximum_page_size must be between 1 and 100")
    return query.model_copy(update={"limit": min(query.limit, maximum_page_size)})


def review_queue_sort_key(task: ReviewTask) -> tuple[int, object, str]:
    """Sort high priority and oldest due/created work first."""

    due = task.due_at or task.created_at
    return (-task.priority, due, task.review_id)
