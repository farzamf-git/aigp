"""Provider-neutral lifecycle for asynchronous managed evaluation jobs.

Evaluation owns launch, bounded polling, terminal-state classification, and
typed failure reporting. Provider adapters supply injected callables, so this
module imports no cloud SDK and never constructs credentials or clients.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Container
from typing import Any

DEFAULT_SUCCESS_STATES = frozenset({"completed", "succeeded", "success"})
DEFAULT_FAILURE_STATES = frozenset(
    {"failed", "stopped", "cancelled", "canceled", "error", "expired"}
)


class JobTimeout(RuntimeError):
    """Raised when a managed evaluation job exceeds its polling budget."""


class JobFailed(RuntimeError):
    """Raised when a managed evaluation job reaches a terminal failure state."""

    def __init__(self, job_id: str, status: str, detail: str | None = None) -> None:
        self.job_id = job_id
        self.status = status
        super().__init__(
            f"evaluation job {job_id!r} ended in {status!r}" + (f": {detail}" if detail else "")
        )


def run_job_to_completion(
    *,
    launch: Callable[[], str],
    poll: Callable[[str], dict[str, Any]],
    status_of: Callable[[dict[str, Any]], str],
    success_states: Container[str] = DEFAULT_SUCCESS_STATES,
    failure_states: Container[str] = DEFAULT_FAILURE_STATES,
    max_attempts: int = 60,
    poll_interval_s: float = 10.0,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """Launch and poll one managed evaluation job until a terminal state.

    The adopting provider supplies the launch, poll, and status-projection
    callables. Polling is bounded by ``max_attempts`` and the sleeper is
    injectable for deterministic tests. The returned mapping is the terminal
    provider response; fetching and normalizing scores remains provider-owned.
    """

    job_id = launch()
    for attempt in range(max_attempts):
        response = poll(job_id)
        status = status_of(response).strip().lower()
        if status in success_states:
            return response
        if status in failure_states:
            raise JobFailed(job_id, status, str(response.get("failureMessage") or ""))
        if attempt < max_attempts - 1:
            sleep(poll_interval_s)
    raise JobTimeout(
        f"evaluation job {job_id!r} did not complete within "
        f"{max_attempts} attempt(s) at {poll_interval_s:g}s"
    )


__all__ = [
    "DEFAULT_FAILURE_STATES",
    "DEFAULT_SUCCESS_STATES",
    "JobFailed",
    "JobTimeout",
    "run_job_to_completion",
]
