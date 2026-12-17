"""Protocol seam for provider-neutral asynchronous evaluation jobs."""

from __future__ import annotations

from collections.abc import Callable, Container
from typing import Any, Protocol


class JobRunner(Protocol):
    """Drive an asynchronous provider job to a terminal response."""

    def __call__(
        self,
        *,
        launch: Callable[[], str],
        poll: Callable[[str], dict[str, Any]],
        status_of: Callable[[dict[str, Any]], str],
        success_states: Container[str] = ...,
        failure_states: Container[str] = ...,
        max_attempts: int = 60,
        poll_interval_s: float = 10.0,
        sleep: Callable[[float], None] = ...,
    ) -> dict[str, Any]: ...
