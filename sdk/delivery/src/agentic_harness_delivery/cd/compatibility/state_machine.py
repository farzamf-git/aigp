"""Compatibility facade for the former ``agentic_harness_delivery.cd.state_machine`` module."""

from agentic_harness_delivery.cd.policy.state_machine import (
    ALLOWED_TRANSITIONS,
    is_terminal,
    require_transition,
)

__all__ = ["ALLOWED_TRANSITIONS", "is_terminal", "require_transition"]
