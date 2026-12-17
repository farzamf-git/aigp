"""Injected Console integration ports."""

from aigp_console_api.integrations.dispatch import (
    WorkRequestDispatcher,
    dispatcher_from_environment,
)

__all__ = ["WorkRequestDispatcher", "dispatcher_from_environment"]
