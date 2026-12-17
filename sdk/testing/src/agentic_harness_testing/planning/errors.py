"""Deterministic planning errors."""


class PlanningError(ValueError):
    """Base error for invalid certification planning input."""


class DependencyGraphError(PlanningError):
    """A capability or probe dependency graph is invalid."""


class SelectionError(PlanningError):
    """A requested profile, capability, or probe cannot be selected."""
