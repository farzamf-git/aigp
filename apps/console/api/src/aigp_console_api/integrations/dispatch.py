"""Asynchronous work-dispatch boundary for hosted CI and CD."""

from __future__ import annotations

import os
from typing import Any, Protocol


class WorkRequestDispatcher(Protocol):
    """Submit bounded work facts to an external durable execution system."""

    def dispatch(self, *, operation: str, detail: dict[str, Any]) -> str:
        """Return the provider request reference."""


def dispatcher_from_environment() -> WorkRequestDispatcher | None:
    """Use local deterministic execution unless a hosted event bus is configured."""

    event_bus_name = os.getenv("AIGP_CONSOLE_EVENT_BUS")
    if not event_bus_name:
        return None
    from aigp_console_api.providers.aws.dispatch import EventBridgeWorkRequestDispatcher

    return EventBridgeWorkRequestDispatcher(
        event_bus_name=event_bus_name,
        region_name=os.getenv("AWS_REGION"),
    )


__all__ = ["WorkRequestDispatcher", "dispatcher_from_environment"]
